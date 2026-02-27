"""WebSocket message handlers for the interview pipeline."""

import asyncio
import json
import logging
import time
from typing import Any
from fastapi import WebSocket

from app.ai_engine.connection_manager import InterviewSession
from app.ai_engine.models.deep_agent import DeepInterviewAgent
from app.ai_engine.prompts import CLOSING_SYSTEM_PROMPT, build_time_message

logger = logging.getLogger(__name__)


class MessageHandler:
    """
    Handles the interview pipeline for a single WebSocket connection.

    Orchestrates ASR -> LLM -> TTS streaming pipeline with proper
    concurrency and cancellation handling.

    The agent (Linda) is fully autonomous. This handler's responsibilities:
    - Pipe audio through ASR -> LLM -> TTS
    - Inject time milestone messages from the system
    - Handle hard-stop conditions (max time/questions)
    - Save conversation to DB after EVERY turn (incremental)
    - Save final results (evaluation + scores) after interview ends
    """

    def __init__(
        self,
        websocket: WebSocket,
        session: InterviewSession,
        asr: Any,
        llm: DeepInterviewAgent,
        tts: Any,
        system_prompt: str = "",
        min_sentence_length: int = 20,
        min_tts_length: int = 40,
    ):
        self.websocket = websocket
        self.session = session
        self.asr = asr
        self.llm = llm
        self.tts = tts
        self.system_prompt = system_prompt
        self.min_sentence_length = min_sentence_length
        self.min_tts_length = min_tts_length

        # Pipeline queues
        self.audio_queue: asyncio.Queue = asyncio.Queue()
        self.transcript_queue: asyncio.Queue = asyncio.Queue()
        self.llm_queue: asyncio.Queue = asyncio.Queue()

    # ─────────────────────────────────────────────────────────────
    # INCREMENTAL DB SAVE — saves conversation after every turn
    # ─────────────────────────────────────────────────────────────

    async def _save_transcript_to_db(self) -> None:
        """Save current conversation transcript to DB incrementally.

        Called after every turn (greeting, each Q&A exchange).
        The transcript is saved to ai_interview_sessions.conversation_transcript
        which is already linked to candidate_email and interview id.

        This ensures no conversation is lost even if the interview
        disconnects unexpectedly.
        """
        session = self.session
        if not session.interview_id or not session.tenant_id:
            return

        try:
            from app.tenant_db import TenantDatabaseManager
            from sqlalchemy import text as sql_text

            # Filter out system time messages for clean transcript
            transcript = [
                msg for msg in session.conversation_history
                if msg["role"] != "system"
            ]

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                session.db_name,
                session.schema_name,
                session.db_host,
                session.db_port,
                "SCHEMA" if session.schema_name else "DATABASE",
            ) as db:
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET conversation_transcript = :transcript, "
                        "    updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {
                        "transcript": json.dumps(transcript),
                        "id": session.interview_id,
                    }
                )
                await db.commit()

            logger.debug(f"[DB] Transcript saved: {len(transcript)} messages for interview {session.interview_id}")

        except Exception as e:
            # Don't crash the interview if DB save fails — log and continue
            logger.warning(f"[DB] Failed to save transcript incrementally: {e}")

    # ─────────────────────────────────────────────────────────────
    # WEBSOCKET HELPERS
    # ─────────────────────────────────────────────────────────────

    async def send_json(self, data: dict) -> None:
        """Send JSON message to client."""
        try:
            await self.websocket.send_json(data)
        except Exception:
            pass

    async def send_bytes(self, data: bytes) -> bool:
        """Send binary data to client. Returns True if successful."""
        try:
            await self.websocket.send_bytes(data)
            return True
        except Exception as e:
            print(f"[WS] Failed to send bytes: {e}")
            self.session.cancel_generation()
            return False

    # ─────────────────────────────────────────────────────────────
    # GREETING — agent introduces herself
    # ─────────────────────────────────────────────────────────────

    async def send_greeting(self) -> None:
        """Generate and send the agent's greeting via LLM + TTS.

        The agent introduces herself naturally based on the system prompt.
        No hardcoded greeting — Linda decides what to say.
        Saves greeting to DB immediately after generation.
        """
        self.session.is_ai_speaking = True

        await self.send_json({
            "type": "tts_loading",
            "message": "Starting interview...",
        })

        # Generate greeting via LLM — empty conversation, agent speaks first
        greeting_text = ""
        sentence_buffer = ""
        chunk_count = 0
        total_bytes = 0
        start_time = time.time()

        # Use an async queue to bridge LLM tokens -> TTS
        tts_text_queue: asyncio.Queue = asyncio.Queue()
        tts_done = asyncio.Event()

        async def generate_greeting():
            nonlocal greeting_text, sentence_buffer
            async for token in self.llm.stream_response(
                conversation_history=[],
                system_prompt=self.system_prompt,
            ):
                if self.session.is_cancelled():
                    break

                await self.send_json({
                    "type": "llm_token",
                    "token": token,
                })

                sentence_buffer += token
                greeting_text += token

                # Send sentence-sized chunks to TTS
                should_send = False
                if any(p in token for p in [".", "!", "?"]):
                    if len(sentence_buffer) >= self.min_tts_length:
                        should_send = True
                elif len(sentence_buffer) >= self.min_tts_length * 1.5:
                    should_send = True

                if should_send:
                    await tts_text_queue.put(sentence_buffer)
                    sentence_buffer = ""

            # Flush remaining text
            if sentence_buffer.strip():
                await tts_text_queue.put(sentence_buffer)
                sentence_buffer = ""

            await tts_text_queue.put(None)  # Signal done

        async def synthesize_greeting():
            nonlocal chunk_count, total_bytes
            while True:
                if self.session.is_cancelled():
                    break

                try:
                    text_chunk = await asyncio.wait_for(
                        tts_text_queue.get(), timeout=0.1
                    )
                except asyncio.TimeoutError:
                    continue

                if text_chunk is None:
                    break

                try:
                    async for audio_chunk in self.tts.synthesize_streaming(text_chunk):
                        if self.session.is_cancelled():
                            break
                        chunk_count += 1
                        total_bytes += len(audio_chunk)
                        await self.send_bytes(audio_chunk)
                except Exception as e:
                    print(f"[Greeting] TTS Error: {e}")

            tts_done.set()

        try:
            await asyncio.gather(generate_greeting(), synthesize_greeting())
        except Exception as e:
            print(f"[Greeting] Error: {e}")

        # Record the greeting in conversation history
        if greeting_text.strip():
            self.session.add_assistant_message(greeting_text)
            await self.send_json({
                "type": "greeting",
                "text": greeting_text,
            })

        print(f"[Greeting] Sent {chunk_count} chunks ({total_bytes} bytes) in {time.time()-start_time:.1f}s")

        await self.send_json({"type": "audio_end"})
        self.session.is_ai_speaking = False

        # Save greeting to DB immediately
        await self._save_transcript_to_db()

    # ─────────────────────────────────────────────────────────────
    # TURN HANDLERS
    # ─────────────────────────────────────────────────────────────

    async def handle_audio_chunk(self, audio_bytes: bytes) -> None:
        """Handle incoming audio chunk from client."""
        await self.audio_queue.put(audio_bytes)

    async def handle_end_turn(self) -> None:
        """Handle end of user's speaking turn."""
        print("[Turn] User ended speaking turn")
        await self.audio_queue.put(None)

    async def handle_interrupt(self) -> None:
        """Handle user interruption during AI speaking."""
        self.session.cancel_generation()
        self.session.is_ai_speaking = False

        while not self.llm_queue.empty():
            try:
                self.llm_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        await self.send_json({"type": "interrupted"})

    # ─────────────────────────────────────────────────────────────
    # EVALUATOR — fire-and-forget background scoring
    # ─────────────────────────────────────────────────────────────

    async def _evaluate_turn_async(
        self, question: str, response: str, question_number: int
    ) -> None:
        """Background evaluator — never blocks the interview pipeline."""
        try:
            # Small delay to avoid hitting Groq rate limit with concurrent
            # API calls (main stream_response runs first)
            await asyncio.sleep(2)
            result = await self.llm.evaluate_turn(
                question=question,
                response=response,
                position=self.session.position,
                experience_level=self.session.experience_level,
            )
            result["question_number"] = question_number
            self.session.add_evaluator_result(result)
            logger.debug(
                f"[Evaluator] Q{question_number}: {result.get('topic')} "
                f"= {result.get('score')}/5 ({result.get('strength')})"
            )
        except Exception as e:
            logger.warning(f"[Evaluator] Error on Q{question_number}: {e}")

    # ─────────────────────────────────────────────────────────────
    # SENTIMENT ANALYZER — fire-and-forget background analysis
    # ─────────────────────────────────────────────────────────────

    async def _analyze_sentiment_async(
        self, question: str, response: str, question_number: int
    ) -> None:
        """Background sentiment analyzer — never blocks the interview pipeline."""
        try:
            # Stagger by 1s after evaluator's 2s delay to avoid rate limits
            await asyncio.sleep(3)
            previous_sentiment = self.session.get_latest_sentiment()
            result = await self.llm.analyze_sentiment(
                question=question,
                response=response,
                turn_number=question_number,
                previous_sentiment=previous_sentiment,
            )
            self.session.add_sentiment_result(result)
            logger.debug(
                f"[Sentiment] Q{question_number}: {result.get('dominant_emotion')} "
                f"(conf={result.get('confidence')}/5, nerv={result.get('nervousness')}/5, "
                f"eng={result.get('engagement')}/5)"
            )
        except Exception as e:
            logger.warning(f"[Sentiment] Error on Q{question_number}: {e}")

    # ─────────────────────────────────────────────────────────────
    # SKIP HANDLING
    # ─────────────────────────────────────────────────────────────

    async def handle_skip_question(self, source: str = "auto") -> None:
        """Handle question skip (auto-timeout or manual).

        Records 'not_answered', tells agent to move on via LLM+TTS.
        """
        print(f"[Skip] Question skipped (source={source})")

        # Record the skip as a user response
        skip_text = "[not_answered]"
        self.session.add_user_message(skip_text)

        # Inject skip system message
        msg_type = "question_auto_skipped" if source == "auto" else "question_skipped"
        skip_msg = build_time_message(msg_type)
        self.session.add_system_message(skip_msg)

        # Reset silence state
        self.session.reset_silence_state()

        # Notify frontend
        await self.send_json({"type": "question_skipped", "source": source})

        # Run LLM+TTS to generate next question (skip ASR)
        await self._process_llm_skip()

    async def _process_llm_skip(self) -> None:
        """Generate agent's next question after a skip — no ASR involved."""
        self.session.reset_cancel()
        self.llm_queue = asyncio.Queue()

        # Inject live time before LLM call
        remaining = self.session.get_remaining_minutes()
        time_msg = build_time_message("live_time", remaining=remaining)
        self.session.add_system_message(time_msg)

        # Check time milestones
        milestone = self.session.check_time_milestones()
        if milestone:
            self.session.add_system_message(milestone)
            print(f"[Time] Injected: {milestone[:60]}...")

        # Check evaluator context injection
        if self.session.should_inject_evaluator_context():
            summary = self.session.get_evaluator_summary()
            if summary:
                ctx_msg = build_time_message("evaluator_context", context_text=summary)
                self.session.add_system_message(ctx_msg)

        # Check sentiment context injection (orchestrator)
        if self.session.should_inject_sentiment_context():
            sentiment_summary = self.session.get_sentiment_summary()
            if sentiment_summary:
                sentiment_msg = build_time_message("evaluator_context", context_text=sentiment_summary)
                self.session.add_system_message(sentiment_msg)

        active_prompt = self.system_prompt
        if self.session.closing_initiated:
            active_prompt = CLOSING_SYSTEM_PROMPT

        # Stream LLM response — wrapped in try/finally to guarantee
        # llm_queue gets None even if Groq API errors
        sentence_buffer = ""
        full_response = ""

        try:
            async for token in self.llm.stream_response(
                self.session.get_messages_for_llm(),
                system_prompt=active_prompt,
            ):
                if self.session.is_cancelled():
                    break

                await self.send_json({"type": "llm_token", "token": token})

                sentence_buffer += token
                full_response += token

                should_send = False
                if any(p in token for p in [".", "!", "?"]):
                    if len(sentence_buffer) >= self.min_tts_length:
                        should_send = True
                elif len(sentence_buffer) >= self.min_tts_length * 1.5:
                    should_send = True

                if should_send:
                    await self.llm_queue.put(sentence_buffer)
                    sentence_buffer = ""
        except Exception as e:
            logger.error(f"[LLM] Error during skip streaming: {e}")
        finally:
            if sentence_buffer.strip():
                await self.llm_queue.put(sentence_buffer)

            if full_response.strip():
                self.session.add_assistant_message(full_response)

            await self.llm_queue.put(None)

        # Run TTS for the skip response
        await self._process_tts()

        # Save transcript
        await self._save_transcript_to_db()

    # ─────────────────────────────────────────────────────────────
    # PROCTORING HANDLER
    # ─────────────────────────────────────────────────────────────

    async def handle_proctor_alert(self, alert_data: dict) -> None:
        """Handle proctoring alert from frontend.

        Records alert on session, injects [SYSTEM] message for
        medium/high severity, triggers auto-terminate if threshold exceeded.
        """
        system_msg = self.session.add_proctoring_alert(alert_data)

        if system_msg:
            self.session.add_system_message(system_msg)
            print(f"[Proctor] Alert injected: {system_msg[:60]}...")

        if self.session.should_auto_terminate():
            print("[Proctor] Auto-terminate threshold reached")
            if not self.session.closing_initiated:
                self.session.initiate_closing("proctoring_violations")
                await self.send_json({
                    "type": "interview_closing",
                    "reason": "proctoring_violations",
                    "question_count": self.session.question_count,
                    "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
                })
                await self.handle_end_interview()

    # ─────────────────────────────────────────────────────────────
    # PIPELINE — ASR -> LLM -> TTS
    # ─────────────────────────────────────────────────────────────

    async def run_pipeline(self) -> None:
        """Run the full ASR -> LLM -> TTS pipeline for one turn."""
        self.session.reset_cancel()

        # Drain stale audio from previous recording (e.g., after auto-skip
        # stopped recording silently without sending end_turn)
        while not self.audio_queue.empty():
            try:
                self.audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        self.transcript_queue = asyncio.Queue()
        self.llm_queue = asyncio.Queue()

        asr_task = asyncio.create_task(self._process_asr())
        llm_task = asyncio.create_task(self._process_llm())
        tts_task = asyncio.create_task(self._process_tts())

        self.session.asr_task = asr_task
        self.session.llm_task = llm_task
        self.session.tts_task = tts_task

        try:
            await asyncio.gather(asr_task, llm_task, tts_task)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[Pipeline] Error in ASR/LLM/TTS pipeline: {e}")
            # Ensure TTS sends audio_end so the frontend doesn't hang
            try:
                await self.send_json({"type": "audio_end"})
                self.session.is_ai_speaking = False
            except Exception:
                pass

    async def _process_asr(self) -> None:
        """Process audio queue through ASR, emit transcripts."""
        all_audio = bytearray()

        self.session.is_user_speaking = True
        await self.send_json({"type": "listening_started"})

        while True:
            if self.session.is_cancelled():
                break

            try:
                chunk = await asyncio.wait_for(
                    self.audio_queue.get(),
                    timeout=0.1,
                )
            except asyncio.TimeoutError:
                continue

            if chunk is None:
                print(f"[ASR] End of speech, total audio: {len(all_audio)} bytes")
                if all_audio:
                    async for result in self.asr.transcribe_final(bytes(all_audio)):
                        print(f"[ASR] FINAL: {result.text}")
                        await self.send_json({
                            "type": "transcript",
                            "text": result.text,
                            "is_final": True,
                        })
                        await self.transcript_queue.put({
                            "text": result.text,
                            "is_final": True,
                        })
                await self.transcript_queue.put({"done": True})
                break

            all_audio.extend(chunk)

        self.session.is_user_speaking = False
        await self.send_json({"type": "listening_ended"})

    async def _process_llm(self) -> None:
        """Accumulate transcript and generate LLM response."""
        final_transcript = ""

        while True:
            if self.session.is_cancelled():
                return

            try:
                result = await asyncio.wait_for(
                    self.transcript_queue.get(),
                    timeout=0.1,
                )
            except asyncio.TimeoutError:
                continue

            if result.get("is_final"):
                final_transcript = result.get("text", "")

            if result.get("done"):
                break

        if not final_transcript.strip():
            print("[LLM] No transcript, skipping LLM")
            await self.llm_queue.put(None)
            return

        print(f"[LLM] Got transcript: {final_transcript}")

        # Simple language detection
        def is_english_text(text: str) -> bool:
            if not text.strip():
                return True
            english_chars = sum(1 for c in text if c.isascii() and (c.isalnum() or c.isspace() or c in ".,!?'-"))
            total_chars = len(text)
            english_ratio = english_chars / total_chars if total_chars > 0 else 1.0
            return english_ratio >= 0.8

        if not is_english_text(final_transcript):
            await self.send_json({
                "type": "language_error",
                "detected_language": "non-english",
                "message": "Let's stay focused on the interview.",
            })
            await self.llm_queue.put(None)
            return

        # Add user message to conversation
        self.session.add_user_message(final_transcript)

        # Fire-and-forget: evaluate + analyze sentiment in background (parallel)
        prev_question = self.session.current_question
        if prev_question and final_transcript.strip():
            asyncio.create_task(self._evaluate_turn_async(
                prev_question, final_transcript, self.session.question_count
            ))
            asyncio.create_task(self._analyze_sentiment_async(
                prev_question, final_transcript, self.session.question_count
            ))

        # Inject evaluator context summary every 3 questions
        if self.session.should_inject_evaluator_context():
            summary = self.session.get_evaluator_summary()
            if summary:
                ctx_msg = build_time_message("evaluator_context", context_text=summary)
                self.session.add_system_message(ctx_msg)
                print(f"[Evaluator] Context injected: {summary[:60]}...")

        # Inject sentiment context summary every 3 questions (orchestrator)
        if self.session.should_inject_sentiment_context():
            sentiment_summary = self.session.get_sentiment_summary()
            if sentiment_summary:
                sentiment_msg = build_time_message("evaluator_context", context_text=sentiment_summary)
                self.session.add_system_message(sentiment_msg)
                print(f"[Sentiment] Context injected: {sentiment_summary[:60]}...")

        # Always inject live remaining time before LLM call
        remaining = self.session.get_remaining_minutes()
        live_time_msg = build_time_message("live_time", remaining=remaining)
        self.session.add_system_message(live_time_msg)

        # Inject time milestone message if needed (before LLM call)
        time_message = self.session.check_time_milestones()
        if time_message:
            self.session.add_system_message(time_message)
            print(f"[Time] Injected: {time_message[:60]}...")

        # Check proctoring auto-terminate
        if self.session.should_auto_terminate() and not self.session.closing_initiated:
            self.session.initiate_closing("proctoring_violations")

        # Reset silence state for next question
        self.session.reset_silence_state()

        # Check hard closing conditions
        closing_reason = self.session.check_closing_conditions(final_transcript)
        if closing_reason and not self.session.closing_initiated:
            self.session.initiate_closing(closing_reason)
            await self.send_json({
                "type": "interview_closing",
                "reason": closing_reason,
                "question_count": self.session.question_count,
                "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
            })

        await self.send_json({
            "type": "processing",
            "user_text": final_transcript,
        })

        # Choose system prompt: closing override or the main autonomous prompt
        active_prompt = self.system_prompt
        if self.session.closing_initiated:
            active_prompt = CLOSING_SYSTEM_PROMPT

        # Stream LLM response — wrapped in try/finally to guarantee
        # llm_queue gets None even if Groq API errors (rate limit, etc.)
        sentence_buffer = ""
        full_response = ""

        try:
            async for token in self.llm.stream_response(
                self.session.get_messages_for_llm(),
                system_prompt=active_prompt,
            ):
                if self.session.is_cancelled():
                    break

                await self.send_json({
                    "type": "llm_token",
                    "token": token,
                })

                sentence_buffer += token
                full_response += token

                should_send = False
                if any(p in token for p in [".", "!", "?"]):
                    if len(sentence_buffer) >= self.min_tts_length:
                        should_send = True
                elif len(sentence_buffer) >= self.min_tts_length * 1.5:
                    should_send = True

                if should_send:
                    await self.llm_queue.put(sentence_buffer)
                    sentence_buffer = ""
        except Exception as e:
            logger.error(f"[LLM] Error during streaming: {e}")
        finally:
            if sentence_buffer.strip():
                await self.llm_queue.put(sentence_buffer)

            if full_response.strip():
                self.session.add_assistant_message(full_response)

            await self.llm_queue.put(None)

        # Save conversation to DB after this turn completes
        # (candidate answer + Linda's response both recorded)
        await self._save_transcript_to_db()

    async def _process_tts(self) -> None:
        """Convert LLM text chunks to audio and stream to client."""
        self.session.is_ai_speaking = True
        await self.send_json({"type": "speaking_started"})

        audio_buffer: asyncio.Queue = asyncio.Queue()
        generation_done = asyncio.Event()

        async def generate_audio():
            while True:
                if self.session.is_cancelled():
                    break

                try:
                    text_chunk = await asyncio.wait_for(
                        self.llm_queue.get(),
                        timeout=0.1,
                    )
                except asyncio.TimeoutError:
                    continue

                if text_chunk is None:
                    break

                await self.send_json({
                    "type": "tts_generating",
                    "text_preview": text_chunk[:30] + "...",
                })
                try:
                    async for audio_chunk in self.tts.synthesize_streaming(text_chunk):
                        if self.session.is_cancelled():
                            break
                        await audio_buffer.put(audio_chunk)
                except Exception as e:
                    print(f"[TTS] Generation error: {e}")

            generation_done.set()
            await audio_buffer.put(None)

        async def stream_audio():
            chunk_count = 0
            total_bytes = 0
            while True:
                if self.session.is_cancelled():
                    break

                try:
                    audio_chunk = await asyncio.wait_for(
                        audio_buffer.get(),
                        timeout=0.1,
                    )
                except asyncio.TimeoutError:
                    if generation_done.is_set() and audio_buffer.empty():
                        break
                    continue

                if audio_chunk is None:
                    break

                chunk_count += 1
                total_bytes += len(audio_chunk)
                await self.send_bytes(audio_chunk)

            print(f"[TTS] Streamed {chunk_count} audio chunks ({total_bytes} bytes total)")

        await asyncio.gather(
            generate_audio(),
            stream_audio(),
        )

        await self.send_json({"type": "audio_end"})
        self.session.is_ai_speaking = False
        await self.send_json({"type": "speaking_ended"})

        # If interview is closing, send final event and save results
        if self.session.closing_initiated:
            print(f"[Interview] Ending - {self.session.closing_reason}")
            await self.send_json({
                "type": "interview_ended",
                "reason": self.session.closing_reason,
                "question_count": self.session.question_count,
                "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
            })
            # Run evaluation and save final results to DB
            await self._save_interview_results()
            # Signal frontend to close WebSocket
            await self.send_json({"type": "auto_disconnect"})

    # ─────────────────────────────────────────────────────────────
    # END INTERVIEW (candidate-initiated)
    # ─────────────────────────────────────────────────────────────

    async def handle_end_interview(self) -> None:
        """Handle candidate's explicit request to end the interview.

        Triggers the closing flow: AI says goodbye, evaluates, saves results.
        Reuses _process_llm and _process_tts by injecting a synthetic transcript.
        """
        print("[Interview] Candidate requested end interview")
        self.session.reset_cancel()

        if not self.session.closing_initiated:
            self.session.initiate_closing("candidate_ended")

        await self.send_json({
            "type": "interview_closing",
            "reason": "candidate_ended",
            "question_count": self.session.question_count,
            "duration_minutes": round(self.session.get_elapsed_minutes(), 1),
        })

        # Setup fresh queues
        self.transcript_queue = asyncio.Queue()
        self.llm_queue = asyncio.Queue()

        # Inject synthetic transcript so _process_llm picks it up
        await self.transcript_queue.put({
            "text": "Please wrap up the interview now.",
            "is_final": True,
        })
        await self.transcript_queue.put({"done": True})

        # Run LLM + TTS concurrently (skip ASR — no audio input needed)
        llm_task = asyncio.create_task(self._process_llm())
        tts_task = asyncio.create_task(self._process_tts())

        self.session.llm_task = llm_task
        self.session.tts_task = tts_task

        try:
            await asyncio.gather(llm_task, tts_task)
        except asyncio.CancelledError:
            pass

    # ─────────────────────────────────────────────────────────────
    # POST-INTERVIEW — evaluation + scoring + final save
    # ─────────────────────────────────────────────────────────────

    async def _save_interview_results(self) -> None:
        """Evaluate all Q&A pairs and save final results to DB.

        At this point the conversation_transcript is already saved
        incrementally. This method:
        1. Reads the full conversation from session memory
        2. Extracts Q&A pairs
        3. Runs the Evaluator agent on each pair
        4. Calculates per-round weighted scores
        5. Runs the Summarizer agent for hiring recommendation
        6. Saves everything (evaluation, scores, summary) to DB
        """
        session = self.session
        if not session.interview_id or not session.tenant_id:
            print("[Save] No interview context, skipping DB save")
            return

        try:
            # Build clean transcript (no system time messages)
            transcript = [
                msg for msg in session.conversation_history
                if msg["role"] != "system"
            ]

            # Build Q&A pairs for evaluation
            pairs = []
            for i, msg in enumerate(transcript):
                if msg["role"] == "user":
                    # Find the interviewer question before this answer
                    question = ""
                    for j in range(i - 1, -1, -1):
                        if transcript[j]["role"] == "assistant":
                            question = transcript[j]["content"]
                            break
                    if question:
                        pairs.append((question, msg["content"]))

            print(f"[Eval] Found {len(pairs)} Q&A pairs to evaluate")

            # Use accumulated evaluator results if available (saves N LLM calls)
            evaluations = []
            overall_scores = []

            if session.evaluator_results:
                print(f"[Eval] Using {len(session.evaluator_results)} accumulated evaluator results")
                for pair_idx, (question, response) in enumerate(pairs):
                    # Find matching evaluator result by question number
                    eval_result = None
                    for er in session.evaluator_results:
                        if er.get("question_number") == pair_idx + 1:
                            eval_result = er
                            break

                    evaluation = {
                        "overall": eval_result.get("score", 3) if eval_result else 3,
                        "topic": eval_result.get("topic", "general") if eval_result else "general",
                        "strength": eval_result.get("strength", "average") if eval_result else "average",
                        "brief_note": eval_result.get("one_line_note", "") if eval_result else "",
                    }
                    # Attach matching sentiment result
                    sentiment_result = None
                    for sr in (session.sentiment_results or []):
                        if sr.get("turn_number") == pair_idx + 1:
                            sentiment_result = {
                                "confidence": sr.get("confidence", 3),
                                "nervousness": sr.get("nervousness", 3),
                                "engagement": sr.get("engagement", 3),
                                "dominant_emotion": sr.get("dominant_emotion", "neutral"),
                                "brief_note": sr.get("brief_note", ""),
                            }
                            break

                    entry = {
                        "question": question,
                        "response": response,
                        "evaluation": evaluation,
                    }
                    if sentiment_result:
                        entry["sentiment"] = sentiment_result
                    evaluations.append(entry)
                    if isinstance(evaluation.get("overall"), (int, float)):
                        overall_scores.append(evaluation["overall"])
            else:
                # Fallback: evaluate each Q&A pair individually (original flow)
                for pair_idx, (question, response) in enumerate(pairs):
                    try:
                        evaluation = await self.llm.evaluate_response(
                            question=question,
                            response=response,
                            position=session.position,
                            experience_level=session.experience_level,
                        )
                        evaluations.append({
                            "question": question,
                            "response": response,
                            "evaluation": evaluation,
                        })
                        if isinstance(evaluation.get("overall"), (int, float)):
                            overall_scores.append(evaluation["overall"])
                        print(f"[Eval] Pair {pair_idx + 1}/{len(pairs)}: score={evaluation.get('overall', 'N/A')}")
                    except Exception as e:
                        print(f"[Eval] Error evaluating Q&A pair {pair_idx}: {e}")

            # Calculate scores — per-round weighted if rounds exist
            avg_score = None
            round_scores = []

            enabled_rounds = session.get_enabled_rounds() if session.has_rounds() else []

            if enabled_rounds and evaluations:
                # Distribute evaluations proportionally across rounds
                total_evals = len(evaluations)
                eval_idx = 0
                for round_cfg in enabled_rounds:
                    pct = round_cfg.get("percentage", 0)
                    round_eval_count = max(1, round(total_evals * pct / 100))
                    round_evals = evaluations[eval_idx:eval_idx + round_eval_count]
                    eval_idx += round_eval_count

                    round_overall_scores = [
                        e["evaluation"].get("overall", 0)
                        for e in round_evals
                        if isinstance(e.get("evaluation", {}).get("overall"), (int, float))
                    ]

                    round_avg = (sum(round_overall_scores) / len(round_overall_scores)) if round_overall_scores else 0
                    round_scores.append({
                        "type": round_cfg.get("type", "unknown"),
                        "percentage": pct,
                        "score": round(round_avg, 2),
                        "questions_asked": len(round_evals),
                        "evaluations": round_evals,
                    })

                # Weighted overall (1-5 scale -> 0-100)
                avg_score = round(sum(
                    (rs["score"] / 5.0 * 100) * rs["percentage"] / 100
                    for rs in round_scores
                    if rs["percentage"] > 0
                ), 1)
            elif overall_scores:
                avg_raw = sum(overall_scores) / len(overall_scores)
                avg_score = round((avg_raw / 5.0) * 100, 1)

            # Generate hiring recommendation using Summarizer agent
            interview_summary = None
            try:
                interview_summary = await self.llm.generate_interview_summary(
                    position=session.position or "General",
                    experience_level=session.experience_level or "",
                    candidate_name=session.candidate_name or "",
                    round_scores=round_scores if round_scores else [],
                    total_questions=session.question_count,
                    duration_minutes=round(session.get_elapsed_minutes(), 1),
                    jd_skills=session.jd_skills or None,
                    candidate_skills=session.candidate_skills,
                )
                print(f"[Summary] Generated: recommendation={interview_summary.get('hiring_recommendation', 'N/A')}")
            except Exception as e:
                print(f"[Summary] Error generating interview summary: {e}")

            ai_evaluation = {
                "evaluations": evaluations,
                "round_scores": round_scores if round_scores else None,
                "interview_summary": interview_summary,
                "sentiment_summary": session.get_sentiment_averages() or None,
                "sentiment_timeline": session.get_sentiment_timeline() or None,
                "total_questions": session.question_count,
                "duration_minutes": round(session.get_elapsed_minutes(), 1),
                "closing_reason": session.closing_reason,
            }

            # Save final results to DB
            from app.tenant_db import TenantDatabaseManager
            from app.services.ai_interview import AIInterviewService
            from uuid import UUID

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                session.db_name,
                session.schema_name,
                session.db_host,
                session.db_port,
                "SCHEMA" if session.schema_name else "DATABASE",
            ) as db:
                service = AIInterviewService(db)

                # Final transcript save + complete interview in ONE transaction
                # (no intermediate commit — prevents search_path loss on pooled connections)
                from sqlalchemy import text as sql_text
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET conversation_transcript = :transcript "
                        "WHERE id = :id"
                    ),
                    {
                        "transcript": json.dumps(transcript),
                        "id": session.interview_id,
                    }
                )

                # complete_interview commits at the end
                await service.complete_interview(
                    interview_id=UUID(session.interview_id),
                    tenant_id=UUID(session.tenant_id),
                    score=avg_score,
                    ai_evaluation=ai_evaluation,
                )

            print(f"[Save] Interview results saved: score={avg_score}, evaluations={len(evaluations)}, rounds={len(round_scores)}, summary={'yes' if interview_summary else 'no'}")

        except Exception as e:
            print(f"[Save] Error saving interview results: {e}")
            import traceback
            traceback.print_exc()

    # ─────────────────────────────────────────────────────────────
    # DISCONNECT SAVE — partial data on abnormal disconnect
    # ─────────────────────────────────────────────────────────────

    async def save_on_disconnect(self) -> None:
        """Save partial interview data when the client disconnects unexpectedly.

        Handles tab close, network drop, etc. Skips if interview already
        completed normally (results already saved by _save_interview_results).
        """
        session = self.session
        if not session.interview_id or not session.tenant_id:
            return

        # Skip if interview already completed normally
        if session.closing_initiated and session.closing_reason not in (
            None, "client_disconnected"
        ):
            # Check if results were already saved
            try:
                from app.tenant_db import TenantDatabaseManager
                from sqlalchemy import text as sql_text

                async with TenantDatabaseManager.get_tenant_session_with_schema(
                    session.db_name,
                    session.schema_name,
                    session.db_host,
                    session.db_port,
                    "SCHEMA" if session.schema_name else "DATABASE",
                ) as db:
                    result = await db.execute(
                        sql_text(
                            "SELECT status FROM ai_interview_sessions WHERE id = :id"
                        ),
                        {"id": session.interview_id},
                    )
                    row = result.fetchone()
                    if row and str(row[0]) == "completed":
                        logger.debug("[Disconnect] Interview already completed, skipping save")
                        return
            except Exception:
                pass

        try:
            from app.tenant_db import TenantDatabaseManager
            from app.services.ai_interview import AIInterviewService
            from sqlalchemy import text as sql_text
            from uuid import UUID

            # Build clean transcript
            transcript = [
                msg for msg in session.conversation_history
                if msg["role"] != "system"
            ]

            if not transcript:
                logger.debug("[Disconnect] No transcript to save")
                return

            # Build partial evaluation from accumulated results
            evaluations = []
            overall_scores = []
            for er in (session.evaluator_results or []):
                evaluations.append({
                    "question": er.get("question", ""),
                    "response": er.get("response", ""),
                    "evaluation": {
                        "overall": er.get("score", 3),
                        "topic": er.get("topic", "general"),
                        "strength": er.get("strength", "average"),
                        "brief_note": er.get("one_line_note", ""),
                    },
                })
                if isinstance(er.get("score"), (int, float)):
                    overall_scores.append(er["score"])

            avg_score = None
            if overall_scores:
                avg_raw = sum(overall_scores) / len(overall_scores)
                avg_score = round((avg_raw / 5.0) * 100, 1)

            ai_evaluation = {
                "evaluations": evaluations,
                "partial": True,
                "disconnect_reason": "client_disconnected",
                "sentiment_summary": session.get_sentiment_averages() or None,
                "sentiment_timeline": session.get_sentiment_timeline() or None,
                "total_questions": session.question_count,
                "duration_minutes": round(session.get_elapsed_minutes(), 1),
            }

            async with TenantDatabaseManager.get_tenant_session_with_schema(
                session.db_name,
                session.schema_name,
                session.db_host,
                session.db_port,
                "SCHEMA" if session.schema_name else "DATABASE",
            ) as db:
                # Save transcript + complete interview in a single transaction
                # (do NOT commit in between — after commit() SQLAlchemy may
                # return the connection to the pool and the next query would
                # get a fresh connection without the tenant search_path set)
                await db.execute(
                    sql_text(
                        "UPDATE ai_interview_sessions "
                        "SET conversation_transcript = :transcript, "
                        "    updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {
                        "transcript": json.dumps(transcript),
                        "id": session.interview_id,
                    },
                )

                # Complete interview with partial data (commits at the end)
                service = AIInterviewService(db)
                try:
                    await service.complete_interview(
                        interview_id=UUID(session.interview_id),
                        tenant_id=UUID(session.tenant_id),
                        score=avg_score,
                        ai_evaluation=ai_evaluation,
                    )
                except ValueError:
                    # Interview already completed — just commit the transcript
                    await db.commit()
                    logger.debug("[Disconnect] Interview already completed")

            print(
                f"[Disconnect] Partial data saved: {len(transcript)} messages, "
                f"score={avg_score}, evaluations={len(evaluations)}"
            )

        except Exception as e:
            logger.error(f"[Disconnect] Error saving partial data: {e}")
            import traceback
            traceback.print_exc()

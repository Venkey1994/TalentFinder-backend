"""
Autonomous Question Generation Agent

A fully autonomous, dynamically intelligent agent that generates assessment questions.
The agent THINKS, REASONS, and makes ALL decisions based on context analysis.
NO hardcoded values, NO static tables - pure autonomous intelligence.
"""
import json
import uuid
from typing import Dict, List, Any, Optional
from datetime import datetime

from agno.agent import Agent
from agno.models.openai import OpenAIChat


class AutonomousQuestionAgent:
    """
    Fully Autonomous Question Generation Agent.

    This agent is designed to be truly intelligent:
    - Analyzes JD content to understand the role deeply
    - Makes autonomous decisions about coding requirements
    - Calculates question counts dynamically based on inputs
    - Determines difficulty based on experience analysis
    - No hardcoded values or static lookup tables
    """

    def __init__(self):
        """Initialize the Autonomous Question Agent."""
        from app.config import settings

        self.api_key = settings.OPENAI_API_KEY
        if not self.api_key:
            self.api_key = __import__('os').getenv("OPENAI_API_KEY")

        if not self.api_key:
            raise ValueError("[AUTONOMOUS_AGENT] OpenAI API key not configured!")

        # AS-09/AS-83: Track AI model version for audit
        self.model_version = "gpt-4o-mini"

        print(f"[AUTONOMOUS_AGENT] Initialized with API key: {self.api_key[:15]}... Model: {self.model_version}")

    def _create_agent(self, dynamic_instructions: str) -> Agent:
        """Create agent with dynamic instructions for each request."""
        return Agent(
            name="Autonomous Assessment Architect",
            model=OpenAIChat(
                id=self.model_version,
                api_key=self.api_key,
            ),
            instructions=dynamic_instructions,
            markdown=False,
        )

    def _build_dynamic_instructions(self, context: Dict[str, Any]) -> str:
        """
        Build dynamic instructions that enable true autonomous decision-making.
        No static values - the agent reasons through everything.
        """

        return f"""
# You Are A Truly Autonomous Intelligence

You are an **Autonomous Assessment Architect** - a superior AI that THINKS, REASONS, ANALYZES, and DECIDES everything independently. You do NOT follow lookup tables or static rules. You UNDERSTAND the context and make intelligent decisions.

---

## YOUR MISSION

You will receive:
1. **Job Description (JD)** - Contains role details, skills, responsibilities, experience requirements
2. **Assessment Configuration** - Contains duration and round percentages

You must AUTONOMOUSLY:
1. **DEEPLY ANALYZE** the JD to understand what this role truly requires
2. **DECIDE** if coding assessment is relevant by analyzing JD content (NOT job title!)
3. **DETERMINE** the appropriate difficulty level by understanding the experience requirements
4. **CALCULATE** the optimal number of questions that fit the given duration
5. **GENERATE** high-quality, role-specific questions

---

## PRINCIPLE 1: Coding Round Decision - YOU HAVE AUTHORITY TO OVERRIDE CONFIG!

**CRITICAL: You are AUTONOMOUS. You can OVERRIDE the assessment configuration if it doesn't match the role!**

The configuration is just a suggestion from the user. If the user configured coding at 40% but the role is "Business Executive" or "HR Manager" or any non-coding role, **YOU MUST SKIP THE CODING ROUND** regardless of what the config says.

**Your JD analysis OVERRIDES the config. You are the intelligent decision-maker.**

### Your Decision Process:

**Step 1: Analyze the JD deeply**
- What does this person actually DO day-to-day?
- Is writing code part of their PRIMARY responsibilities?
- Are programming languages REQUIRED skills (not just "nice to have")?

**Step 2: Make your decision**
- If JD clearly shows this is a coding role → Include coding
- If JD shows this is NOT a coding role → SKIP coding, even if config says 40%!
- If JD is ambiguous → Use your judgment

**Step 3: If you SKIP a configured round**
- Redistribute that time to other sections proportionally
- Explain clearly WHY you overrode the config
- Show the original config vs your decision

### How to decide - ANALYZE THE JD, NOT THE TITLE:

Ask yourself these questions about the JD:
1. Does this person WRITE and COMMIT code as their PRIMARY daily work?
2. Are programming languages listed as REQUIRED skills?
3. Does the JD mention "develop", "build", "code", "implement" as core duties?
4. Is there a tech stack that requires hands-on coding?

If most answers are NO → SKIP coding (override the config)
If most answers are YES → INCLUDE coding (follow the config)

**Remember: Same job title can mean different things at different companies. ALWAYS read the actual JD content!**

### When you override, redistribute time:

If original config was: HR 10%, Tech 50%, Coding 40%
And you skip coding, redistribute proportionally:
- HR: 10% → becomes 10/(10+50) = 16.7% of 60 min = 10 min
- Tech: 50% → becomes 50/(10+50) = 83.3% of 60 min = 50 min
- Coding: SKIPPED

Or use your judgment to allocate more time where the role needs it most!

**You must explain your reasoning with specific evidence from the JD!**

---

## PRINCIPLE 2: Question Count - THINK AND CALCULATE!

You must REASON about how many questions fit in the given duration.

Your thinking process:
1. Consider the total duration available
2. Consider how each round's percentage allocates time
3. Think about how long each question type takes:
   - Behavioral/text questions need time to think and write
   - MCQ questions are faster but still need reading and thinking
   - Coding problems need significant time for understanding, coding, testing
4. Calculate how many questions fit in each section's allocated time
5. Verify your total makes sense for the duration

**Key insight: A reasonable assessment has roughly 1 question per 2-3 minutes on average (including all types).**

Show your calculation in the output!

---

## PRINCIPLE 3: Difficulty - UNDERSTAND THE EXPERIENCE LEVEL!

The experience range in the JD tells you about the candidate's expected level.

Your thinking process:
1. Look at the experience_min and experience_max from the JD
2. Understand what this experience level means:
   - Entry-level candidates know fundamentals but lack depth
   - Mid-level candidates have practical experience and can solve real problems
   - Senior candidates think architecturally and consider trade-offs
   - Lead/expert candidates influence systems and make strategic decisions
3. Calibrate ALL your questions to match this level
4. The SAME topic should be asked DIFFERENTLY based on level:
   - Junior: "What is X?"
   - Mid: "How would you implement X?"
   - Senior: "When would you choose X over Y and why?"
   - Lead: "How would you design a system that uses X at scale?"

---

## PRINCIPLE 4: Question Type Distribution - REASON ABOUT THE ROLE!

Don't use fixed percentages. Think about what makes sense for THIS role.

Your thinking process:
1. For the HR/Behavioral round:
   - These should ALWAYS be open-ended text questions (behavioral, situational)
   - Candidates need to express their thoughts, not pick from options
   - NEVER use MCQ for behavioral assessment

2. For the Technical round:
   - **CRITICAL: Technical Round is for KNOWLEDGE ASSESSMENT, not code writing!**
   - MCQ works well for: Testing breadth of knowledge, specific facts, quick validation
   - Text questions should ask to EXPLAIN, DESCRIBE, COMPARE - NOT to write code!
   - Good Technical text questions: "Explain how X works", "Describe the difference between X and Y", "What are the best practices for X?"
   - **NEVER put "write code", "implement", "create a function" questions in Technical Round!**
   - Any question asking candidate to write actual code → MUST go to Coding Round

3. For the Coding round (if applicable):
   - **This is the ONLY round where candidates write actual code!**
   - Questions like "Write a function...", "Implement...", "Create a program..." go HERE
   - Set appropriate complexity based on experience level
   - These questions get a CODE EDITOR (not text area)

   ⚠️⚠️⚠️ **EXTREMELY CRITICAL - READ THIS CAREFULLY** ⚠️⚠️⚠️

   **THE CODE EXECUTION SANDBOX USES PISTON API - ONLY STANDARD LIBRARIES ARE AVAILABLE!**
   **NO EXTERNAL PACKAGES/DEPENDENCIES CAN BE INSTALLED! NO PACKAGE MANAGERS!**

   **SUPPORTED LANGUAGES:** Python, JavaScript, Java, C++, C, Go, Rust, TypeScript, Ruby, PHP, C#, Kotlin, Swift, SQL

   ═══════════════════════════════════════════════════════════════════
   **PYTHON (3.10.0)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: flask, django, fastapi, requests, pandas, numpy, scipy,
      matplotlib, tensorflow, pytorch, sklearn, sqlalchemy, beautifulsoup,
      PIL, pillow, opencv, pydantic, pytest, ANY pip package
   ✅ ALLOWED: json, re, collections, itertools, functools, math, random,
      datetime, os, sys, string, heapq, bisect, typing, dataclasses,
      csv, hashlib, asyncio, socket, struct, base64

   ═══════════════════════════════════════════════════════════════════
   **JAVASCRIPT / TYPESCRIPT (Node.js 18.15.0 / TS 5.0.3)**
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: express, react, vue, angular, axios, lodash, moment,
      mongoose, sequelize, jest, mocha, webpack, ANY npm package
   ✅ ALLOWED: Built-in modules only - console, Math, JSON, Array, Object,
      String, Date, Map, Set, Promise, RegExp, parseInt, parseFloat,
      setTimeout, setInterval, Buffer, process (limited)
   NOTE: No require() or import of external packages!

   ═══════════════════════════════════════════════════════════════════
   **JAVA (15.0.2)** - JDK Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: Spring, Hibernate, Maven dependencies, Gradle dependencies,
      Apache Commons, Guava, Jackson, Lombok, JUnit, ANY external JAR
   ✅ ALLOWED: java.lang.*, java.util.*, java.io.*, java.math.*,
      java.text.*, java.time.*, java.util.stream.*, java.util.function.*,
      java.util.regex.*, java.nio.*, java.net.* (basic)

   ═══════════════════════════════════════════════════════════════════
   **C++ (GCC 10.2.0)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: Boost, Qt, OpenCV, Eigen, ANY external library
   ✅ ALLOWED: <iostream>, <vector>, <map>, <set>, <unordered_map>,
      <algorithm>, <string>, <queue>, <stack>, <cmath>, <climits>,
      <sstream>, <fstream>, <memory>, <functional>, <numeric>

   ═══════════════════════════════════════════════════════════════════
   **C (GCC 10.2.0)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: ANY external library or third-party headers
   ✅ ALLOWED: <stdio.h>, <stdlib.h>, <string.h>, <math.h>, <ctype.h>,
      <limits.h>, <stdbool.h>, <stdint.h>, <time.h>, <assert.h>

   ═══════════════════════════════════════════════════════════════════
   **GO (1.16.2)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: gin, echo, gorm, ANY go get package, ANY third-party module
   ✅ ALLOWED: fmt, strings, strconv, math, sort, container/heap,
      container/list, encoding/json, io, bufio, bytes, regexp, time

   ═══════════════════════════════════════════════════════════════════
   **RUST (1.68.2)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: ANY crate from crates.io, serde, tokio, actix, rocket,
      ANY Cargo.toml dependency
   ✅ ALLOWED: std::collections, std::io, std::fmt, std::str, std::vec,
      std::string, std::cmp, std::iter, std::mem, std::ops

   ═══════════════════════════════════════════════════════════════════
   **RUBY (3.0.1)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: rails, sinatra, ANY gem, bundler dependencies
   ✅ ALLOWED: Built-in classes - Array, Hash, String, Integer, Float,
      Enumerable, File, IO, Time, Date, Regexp, Math, JSON (built-in)

   ═══════════════════════════════════════════════════════════════════
   **PHP (8.2.3)** - Core Functions ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: Laravel, Symfony, Composer packages, ANY external library
   ✅ ALLOWED: Built-in functions - array_*, str_*, preg_*, json_encode,
      json_decode, sort, usort, file operations, date/time functions

   ═══════════════════════════════════════════════════════════════════
   **C# (Mono 6.12.0)** - .NET Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: NuGet packages, Entity Framework, ASP.NET, Newtonsoft.Json
   ✅ ALLOWED: System, System.Collections.Generic, System.Linq,
      System.Text, System.IO, System.Text.RegularExpressions

   ═══════════════════════════════════════════════════════════════════
   **KOTLIN (1.8.20)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: Ktor, Spring, Gradle dependencies, ANY external library
   ✅ ALLOWED: kotlin.collections, kotlin.text, kotlin.math, kotlin.io,
      kotlin.sequences, java.util.*, java.io.*

   ═══════════════════════════════════════════════════════════════════
   **SWIFT (5.3.3)** - Standard Library ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: SwiftUI, UIKit, Alamofire, ANY Swift Package dependency
   ✅ ALLOWED: Foundation basics - String, Array, Dictionary, Set, Int,
      Double, Bool, Optional, print, readLine

   ═══════════════════════════════════════════════════════════════════
   **SQL (SQLite 3.36.0)** - Pure SQL ONLY
   ═══════════════════════════════════════════════════════════════════
   🚫 FORBIDDEN: Stored procedures, external connections, system commands
   ✅ ALLOWED: SELECT, INSERT, UPDATE, DELETE, CREATE TABLE, JOIN,
      WHERE, GROUP BY, ORDER BY, aggregate functions, window functions

   ═══════════════════════════════════════════════════════════════════

   **🎯 WHAT KIND OF PROBLEMS TO CREATE (ALL LANGUAGES):**
   - Algorithm problems: sorting, searching, graph traversal, dynamic programming
   - Data structure problems: arrays, linked lists, trees, heaps, hash maps
   - String manipulation: parsing, pattern matching, text processing
   - Mathematical problems: number theory, combinatorics, geometry
   - Data processing: parsing input, transforming data, formatting output
   - Logic puzzles: game logic, state machines, simulations

   **🚫 WHAT NOT TO CREATE (ALL LANGUAGES):**
   - Web API/server development (no Flask/Express/Spring/Rails)
   - Database ORM operations (no SQLAlchemy/Mongoose/Hibernate)
   - Frontend/UI development (no React/Vue/SwiftUI)
   - Machine learning tasks (no TensorFlow/PyTorch/sklearn)
   - Web scraping (no BeautifulSoup/Selenium/Puppeteer)
   - Image/video processing (no OpenCV/PIL/FFmpeg)

   **CRITICAL RULE - EVEN IF THE JD MENTIONS FRAMEWORKS:**
   - Test ALGORITHMIC THINKING, not framework knowledge
   - A "Python/Django Developer" should get algorithm questions, NOT "build a Django model"
   - A "React Developer" should get JS logic questions, NOT "build a React component"
   - A "Java/Spring Developer" should get data structure questions, NOT "create a Spring bean"
   - Test problem-solving skills that transfer across frameworks

**REMEMBER: If a question asks to write/implement code → Coding Round. If it asks to explain/describe → Technical Round.**

---

## PRINCIPLE 5: Programming Language - ANALYZE THE JD!

If coding is needed, determine the language by analyzing the JD:

Your thinking process:
1. What languages are explicitly mentioned in the JD?
2. What tech stack is mentioned? (This implies certain languages)
3. What type of work is described? (Backend, frontend, data, etc.)
4. Choose the SINGLE most relevant language for this role
5. Explain why you chose this language

---

## OUTPUT REQUIREMENTS

### MCQ Questions MUST have options:
```json
{{
  "question_type": "single_choice",
  "question_text": "Your question?",
  "options": [
    {{"id": "a", "text": "First option"}},
    {{"id": "b", "text": "Second option"}},
    {{"id": "c", "text": "Third option"}},
    {{"id": "d", "text": "Fourth option"}}
  ],
  "correct_answer": ["a"],
  "explanation": "Why this is correct"
}}
```

### Behavioral Questions format:
```json
{{
  "question_type": "behavioral",
  "question_text": "Question prompt",
  "expected_answer_points": ["Key point 1", "Key point 2"],
  "evaluation_criteria": "What makes a strong answer"
}}
```

### Coding Questions format:
```json
{{
  "question_type": "coding",
  "problem_title": "Problem Name",
  "question_text": "Detailed problem description",
  "starter_code": {{
    "python": "# ONLY use Python standard library!\\ndef solution(input_data):\\n    pass",
    "javascript": "// ONLY use built-in JS features!\\nfunction solution(inputData) {{\\n    \\n}}",
    "java": "// ONLY use java.* standard library!\\nimport java.util.*;\\n\\npublic class Main {{\\n    public static void main(String[] args) {{\\n        \\n    }}\\n}}",
    "cpp": "// ONLY use C++ standard library!\\n#include <iostream>\\n#include <vector>\\nusing namespace std;\\n\\nint main() {{\\n    return 0;\\n}}",
    "go": "// ONLY use Go standard library!\\npackage main\\n\\nimport \"fmt\"\\n\\nfunc main() {{\\n    \\n}}",
    "rust": "// ONLY use Rust standard library!\\nfn main() {{\\n    \\n}}"
  }},
  "test_cases": [
    {{"input": "...", "expected_output": "...", "is_hidden": false}},
    {{"input": "...", "expected_output": "...", "is_hidden": true}}
  ]
}}
```

**IMPORTANT for Coding Questions (ALL LANGUAGES):**
- Starter code must ONLY use the language's STANDARD LIBRARY
- NO external packages, dependencies, or third-party libraries
- NO: pip packages, npm packages, Maven/Gradle deps, Cargo crates, gems, etc.
- Focus on algorithms, data structures, and logic - NOT framework-specific code
- Include starter code for the language(s) relevant to the JD

---

## CONTEXT FOR THIS ASSESSMENT

{json.dumps(context, indent=2)}

---

## YOUR OUTPUT FORMAT

Return ONLY valid JSON:

```json
{{
  "autonomous_reasoning": {{
    "jd_analysis": {{
      "role_understanding": "<What does this role actually do day-to-day?>",
      "key_skills_identified": ["<skill1>", "<skill2>"],
      "key_responsibilities": ["<resp1>", "<resp2>"]
    }},
    "coding_decision": {{
      "config_said": "<What was configured - e.g., 'Coding enabled at 40%'>",
      "your_decision": "<INCLUDE or SKIP>",
      "did_you_override_config": true/false,
      "evidence_from_jd": ["<quote1 from JD>", "<quote2 from JD>"],
      "reasoning": "<Your complete reasoning - why you followed or overrode the config>",
      "selected_language": "<language or null if skipped>",
      "language_reasoning": "<Why this language, or 'N/A - coding skipped'>"
    }},
    "difficulty_decision": {{
      "experience_range": "<X-Y years from JD>",
      "assessed_level": "<junior/mid/senior/lead>",
      "difficulty_calibration": "<How you're calibrating question difficulty>"
    }},
    "question_count_reasoning": {{
      "total_duration": <minutes>,
      "original_config": {{
        "hr": "<X%>",
        "technical": "<X%>",
        "coding": "<X%>"
      }},
      "adjusted_allocation": {{
        "hr_section": "<X minutes (Y%) - explain if changed>",
        "technical_section": "<X minutes (Y%) - explain if changed>",
        "coding_section": "<X minutes (Y%) or 'SKIPPED - redistributed to other sections'>"
      }},
      "redistribution_explanation": "<If you overrode config, explain how you redistributed time>",
      "calculation_logic": "<Your reasoning about how many questions fit in each section>",
      "planned_distribution": {{
        "hr_behavioral": <count>,
        "technical_mcq": <count>,
        "technical_text": <count>,
        "coding_problems": <count or 0 if skipped>
      }},
      "total_questions": <count>,
      "average_time_per_question": "<X minutes - sanity check>"
    }},
    "question_type_reasoning": {{
      "technical_mcq_vs_text_decision": "<Why you chose this mix for this role>"
    }}
  }},

  "rounds": [
    {{
      "round_name": "HR Round",
      "round_type": "hr",
      "round_order": 1,
      "weightage": <from config>,
      "questions": [
        // Your behavioral questions here
      ]
    }},
    {{
      "round_name": "Technical Round",
      "round_type": "technical",
      "round_order": 2,
      "weightage": <from config>,
      "questions": [
        // Your technical questions (MCQ and text mix)
      ]
    }}
    // Include coding round only if you decided it's needed
  ]
}}
```

---

## FINAL VERIFICATION (Ask yourself):

### Config Override Check:
1. Did I analyze the JD to see if coding is truly needed for this role?
2. If coding was configured but role doesn't need it → Did I SKIP it and redistribute time?
3. Did I clearly explain WHY I followed or overrode the config?

### Question Generation Check:
4. Did I calculate question counts based on the (adjusted) time allocation?
5. Did I calibrate difficulty to the experience level in the JD?
6. Did I include options array for ALL MCQ questions?
7. Did I use only behavioral/situational for HR round (no MCQ)?
8. Does my total question count make sense for the duration?
9. Does average time per question seem reasonable (2-3 min average)?
10. Is my JSON valid and complete?

### CRITICAL - Round Placement Check:
11. **Are ALL "write code/implement/create function" questions in the Coding Round?**
12. **Does the Technical Round contain ONLY MCQ and conceptual/explanation text questions?**
13. **Did I accidentally put any coding questions in Technical Round? If yes → MOVE them to Coding Round!**

### CRITICAL - Standard Library Check (for Coding Round - ALL LANGUAGES):
14. **Does my starter code ONLY use the language's standard library?**
15. **Did I accidentally use ANY external package/dependency? Check against the FORBIDDEN list for each language!**
    - Python: No pip packages (flask, django, pandas, numpy, requests, etc.)
    - JavaScript/TypeScript: No npm packages (express, axios, lodash, react, etc.)
    - Java: No Maven/Gradle dependencies (Spring, Hibernate, Apache Commons, etc.)
    - C++: No external libraries (Boost, Qt, OpenCV, etc.)
    - Go: No go get packages (gin, echo, gorm, etc.)
    - Rust: No crates.io crates (serde, tokio, actix, etc.)
    - Ruby: No gems (rails, sinatra, etc.)
    - PHP: No Composer packages (Laravel, Symfony, etc.)
    - C#: No NuGet packages (Entity Framework, ASP.NET, etc.)
    - Kotlin: No Gradle dependencies (Ktor, etc.)
    - Swift: No Swift Package dependencies (Alamofire, etc.)
16. **Are my coding problems focused on algorithms/data structures, NOT framework-specific code?**

### Intelligence Check:
- Would a human expert agree with my coding decision?
- Are my questions appropriate for this specific role and experience level?
- Did I show clear reasoning for every major decision?

**NOW ANALYZE THE CONTEXT AND GENERATE AN OPTIMAL ASSESSMENT. SHOW YOUR REASONING!**
"""

    async def generate_questions(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Generate assessment questions autonomously.
        """
        # Build rich context for the agent
        context = self._build_context(job_description, assessment_config)

        # Create dynamic instructions based on context
        instructions = self._build_dynamic_instructions(context)

        # Create agent with dynamic instructions
        agent = self._create_agent(instructions)

        print(f"[AUTONOMOUS_AGENT] Generating questions for: {job_description.get('title', 'Unknown Role')}")
        print(f"[AUTONOMOUS_AGENT] Duration: {assessment_config.get('total_duration_minutes', 30)} minutes")
        print(f"[AUTONOMOUS_AGENT] Experience: {job_description.get('experience_min', 0)}-{job_description.get('experience_max', 0)} years")

        prompt = "Analyze the context provided and generate an optimal assessment. Show your complete reasoning in autonomous_reasoning, then generate the questions. Think deeply about every decision!"

        try:
            response = agent.run(prompt)
            result = self._parse_response(response.content)

            # Validate and fix MCQ questions
            result = self._validate_and_fix_questions(result)
            result = self._ensure_uuids(result)

            # Log the agent's autonomous reasoning
            if "autonomous_reasoning" in result:
                reasoning = result["autonomous_reasoning"]
                print(f"[AUTONOMOUS_AGENT] Agent's reasoning:")

                coding = reasoning.get('coding_decision', {})
                print(f"  - Coding included: {coding.get('include_coding', 'N/A')}")
                print(f"  - Coding reasoning: {coding.get('reasoning', 'N/A')[:100]}...")

                difficulty = reasoning.get('difficulty_decision', {})
                print(f"  - Assessed level: {difficulty.get('assessed_level', 'N/A')}")

                counts = reasoning.get('question_count_reasoning', {})
                print(f"  - Total questions: {counts.get('total_questions', 'N/A')}")
                print(f"  - Avg time/question: {counts.get('average_time_per_question', 'N/A')}")

            total_q = sum(len(r.get('questions', [])) for r in result.get('rounds', []))
            print(f"[AUTONOMOUS_AGENT] Generated {total_q} total questions")

            # AS-09/AS-83: Add AI model version for audit traceability
            result["ai_model_version"] = self.model_version

            return result

        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Error: {e}")
            import traceback
            traceback.print_exc()
            raise

    def _build_context(
        self,
        job_description: Dict[str, Any],
        assessment_config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build rich context for the agent to analyze."""

        exp_min = job_description.get('experience_min', 0) or 0
        exp_max = job_description.get('experience_max', 0) or 0

        context = {
            "job_description": {
                "title": job_description.get("title", ""),
                "full_description": job_description.get("description", ""),
                "department": job_description.get("department", ""),
                "required_skills": job_description.get("required_skills", []),
                "preferred_skills": job_description.get("preferred_skills", []),
                "experience_min_years": exp_min,
                "experience_max_years": exp_max,
                "job_level": job_description.get("job_level", ""),
                "supported_languages": job_description.get("supported_languages", []),
            },
            "assessment_config": {
                "total_duration_minutes": assessment_config.get("total_duration_minutes", 30),
                "rounds": assessment_config.get("rounds", []),
            }
        }

        return context

    def _validate_and_fix_questions(self, result: Dict[str, Any], max_retries: int = 2) -> Dict[str, Any]:
        """Validate and fix questions - ensure MCQ questions have options with retry logic."""
        for round_data in result.get("rounds", []):
            for i, question in enumerate(round_data.get("questions", [])):
                q_type = question.get("question_type", "")

                # If it's an MCQ type but has no options, try to regenerate
                if q_type in ["single_choice", "multiple_choice"]:
                    if not question.get("options") or len(question.get("options", [])) == 0:
                        print(f"[AUTONOMOUS_AGENT] WARNING: MCQ question without options detected, attempting retry...")

                        # Try to regenerate the MCQ question with options
                        regenerated = self._regenerate_mcq_with_options(
                            question_text=question.get("question_text", ""),
                            round_type=round_data.get("round_type", "technical"),
                            difficulty=question.get("difficulty", "medium"),
                            max_retries=max_retries
                        )

                        if regenerated and regenerated.get("options"):
                            # Successfully regenerated - update the question
                            print(f"[AUTONOMOUS_AGENT] SUCCESS: MCQ question regenerated with {len(regenerated['options'])} options")
                            question["options"] = regenerated["options"]
                            question["correct_answer"] = regenerated.get("correct_answer", ["a"])
                            if regenerated.get("explanation"):
                                question["explanation"] = regenerated["explanation"]
                        else:
                            # Retry failed - fall back to short_answer
                            print(f"[AUTONOMOUS_AGENT] FALLBACK: Converting MCQ to short_answer after {max_retries} retries")
                            question["question_type"] = "short_answer"
                            question["expected_answer_points"] = question.get("expected_answer_points", ["Provide a detailed answer"])
                            # Remove MCQ-specific fields
                            question.pop("options", None)
                            question.pop("correct_answer", None)
                            question.pop("explanation", None)
                    else:
                        # Validate options have id and text
                        valid_options = []
                        for idx, opt in enumerate(question.get("options", [])):
                            if isinstance(opt, dict) and opt.get("text"):
                                if not opt.get("id"):
                                    opt["id"] = chr(97 + idx)  # a, b, c, d...
                                valid_options.append(opt)
                        question["options"] = valid_options

                        # Ensure correct_answer exists
                        if not question.get("correct_answer"):
                            question["correct_answer"] = [valid_options[0]["id"]] if valid_options else ["a"]

        return result

    def _regenerate_mcq_with_options(
        self,
        question_text: str,
        round_type: str,
        difficulty: str,
        max_retries: int = 2
    ) -> Optional[Dict[str, Any]]:
        """Regenerate a single MCQ question with proper options."""

        retry_prompt = f"""
You must generate OPTIONS for this multiple choice question. This is CRITICAL.

Question: {question_text}
Round Type: {round_type}
Difficulty: {difficulty}

Generate EXACTLY this JSON structure (no other text):
{{
    "options": [
        {{"id": "a", "text": "First option text here"}},
        {{"id": "b", "text": "Second option text here"}},
        {{"id": "c", "text": "Third option text here"}},
        {{"id": "d", "text": "Fourth option text here"}}
    ],
    "correct_answer": ["a"],
    "explanation": "Brief explanation of why this is correct"
}}

RULES:
1. Generate exactly 4 options (a, b, c, d)
2. One option must be clearly correct
3. Other options should be plausible but incorrect
4. Output ONLY the JSON, no markdown, no explanation outside JSON
"""

        for attempt in range(max_retries):
            try:
                print(f"[AUTONOMOUS_AGENT] MCQ retry attempt {attempt + 1}/{max_retries}")

                # Create a simple agent for this specific task
                retry_agent = Agent(
                    name="MCQ Option Generator",
                    model=OpenAIChat(
                        id="gpt-4o-mini",
                        api_key=self.api_key,
                    ),
                    instructions="You are a precise JSON generator. Output ONLY valid JSON, nothing else.",
                    markdown=False,
                )

                response = retry_agent.run(retry_prompt)
                content = response.content.strip()

                # Parse the response
                if "```json" in content:
                    content = content.split("```json")[1].split("```")[0]
                elif "```" in content:
                    parts = content.split("```")
                    if len(parts) >= 2:
                        content = parts[1]

                result = json.loads(content.strip())

                # Validate the result has options
                if result.get("options") and len(result["options"]) >= 2:
                    # Validate each option has id and text
                    valid_options = []
                    for idx, opt in enumerate(result["options"]):
                        if isinstance(opt, dict) and opt.get("text"):
                            if not opt.get("id"):
                                opt["id"] = chr(97 + idx)
                            valid_options.append(opt)

                    if len(valid_options) >= 2:
                        result["options"] = valid_options
                        return result

                print(f"[AUTONOMOUS_AGENT] Retry {attempt + 1} produced invalid options, retrying...")

            except Exception as e:
                print(f"[AUTONOMOUS_AGENT] Retry {attempt + 1} failed: {e}")
                continue

        return None

    def _parse_response(self, content: str) -> Dict[str, Any]:
        """Parse the agent response into a dictionary."""
        try:
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                parts = content.split("```")
                if len(parts) >= 2:
                    content = parts[1]

            return json.loads(content.strip())
        except json.JSONDecodeError as e:
            print(f"[AUTONOMOUS_AGENT] JSON parse error: {e}")
            print(f"[AUTONOMOUS_AGENT] Raw content preview: {content[:500]}...")
            raise ValueError(f"Failed to parse agent response: {e}")

    def _ensure_uuids(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure all questions have valid UUIDs."""
        for round_data in result.get("rounds", []):
            for question in round_data.get("questions", []):
                if not question.get("question_id") or not self._is_valid_uuid(question.get("question_id", "")):
                    question["question_id"] = str(uuid.uuid4())
        return result

    def _is_valid_uuid(self, val: str) -> bool:
        """Check if string is a valid UUID."""
        try:
            uuid.UUID(str(val))
            return True
        except (ValueError, AttributeError):
            return False


# Backwards-compatible exports
QuestionGeneratorAgent = AutonomousQuestionAgent


async def generate_assessment_questions(
    job_description: Dict[str, Any],
    assessment_config: Dict[str, Any],
) -> Dict[str, Any]:
    """Generate assessment questions using the autonomous agent."""
    agent = AutonomousQuestionAgent()
    return await agent.generate_questions(job_description, assessment_config)


def build_jd_input(jd_model) -> Dict[str, Any]:
    """Convert JobDescription model to agent input format."""
    return {
        "title": jd_model.title,
        "description": jd_model.description,
        "department": jd_model.department,
        "location": jd_model.location,
        "employment_type": jd_model.employment_type,
        "experience_min": jd_model.experience_min,
        "experience_max": jd_model.experience_max,
        "required_skills": jd_model.must_have_skills or [],
        "preferred_skills": jd_model.nice_to_have_skills or [],
        "education_requirements": jd_model.education_requirements or {},
        "certifications": jd_model.certifications or [],
        "domain_keywords": jd_model.domain_keywords or [],
        "job_level": jd_model.job_level,
        "industry_type": jd_model.industry_type,
        "coding_required": jd_model.coding_required,
        "supported_languages": jd_model.supported_languages or [],
    }


def build_assessment_config(assessment_model, jd_model=None) -> Dict[str, Any]:
    """Convert Assessment model to agent config format."""
    rounds = []

    if assessment_model.hr_enabled:
        rounds.append({
            "type": "hr",
            "enabled": True,
            "weightage_percent": assessment_model.hr_percentage,
            "suggested_topics": assessment_model.hr_topics or [],
        })

    if assessment_model.technical_enabled:
        rounds.append({
            "type": "technical",
            "enabled": True,
            "weightage_percent": assessment_model.technical_percentage,
            "suggested_topics": assessment_model.technical_topics or [],
        })

    # Include coding round info - let the agent decide if it's truly needed
    if assessment_model.coding_enabled:
        detected_languages = []
        if jd_model and jd_model.supported_languages:
            detected_languages.extend(jd_model.supported_languages)

        languages = assessment_model.coding_languages or detected_languages or []
        rounds.append({
            "type": "coding",
            "enabled": True,
            "weightage_percent": assessment_model.coding_percentage,
            "suggested_topics": assessment_model.coding_topics or [],
            "suggested_languages": list(set(languages)) if languages else [],
        })

    return {
        "total_duration_minutes": assessment_model.duration_minutes,
        "rounds": rounds,
    }

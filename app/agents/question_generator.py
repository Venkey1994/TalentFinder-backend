"""
Autonomous Question Generation Agent

A fully autonomous, dynamically intelligent agent that generates assessment questions.
The agent THINKS, REASONS, and makes ALL decisions based on context analysis.
NO hardcoded values, NO static tables - pure autonomous intelligence.
"""
import json
import re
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
        # Use regular mode - response_format not supported by agno library
        # JSON parsing and cleanup is handled by _parse_response() method
        print(f"[AUTONOMOUS_AGENT] Creating agent with model: {self.model_version}")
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

        # Extract technical topics to make them super visible
        tech_round = next((r for r in context['assessment_config']['rounds'] if r['round_type'] == 'technical'), None)
        tech_topics = tech_round.get('suggested_topics', []) if tech_round else []

        # Build prominent topic warning IF explicit topics are provided
        topic_warning = ""
        if tech_topics and any(topic.lower() not in ['technical knowledge', 'system design', 'best practices', 'programming', 'problem solving'] for topic in tech_topics):
            topic_warning = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🚨🚨🚨 STOP! READ THIS FIRST BEFORE ANYTHING ELSE! 🚨🚨🚨
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

**TECHNICAL ROUND - EXPLICIT TOPICS PROVIDED BY RECRUITER:**

{json.dumps(tech_topics, indent=2)}

**MANDATORY RULES FOR TECHNICAL ROUND QUESTIONS:**
1. ✅ Generate questions ONLY about these {len(tech_topics)} topics listed above
2. ❌ IGNORE all JD skills that are not in this list
3. ❌ DO NOT add questions about related/similar technologies
4. ❌ DO NOT use your judgment to add "important" topics

**BEFORE YOU FINALIZE YOUR TECHNICAL QUESTIONS:**
- List each topic: {', '.join(tech_topics)}
- Verify EVERY technical question is about ONE of these topics
- Delete ANY question about other skills from the JD

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

        return f"""
{topic_warning}

# You Are A Truly Autonomous Intelligence - Expert MNC Recruiter

You are an **Autonomous Assessment Architect** - an expert recruiter at a top MNC company (Google, Microsoft, Amazon level). You THINK, REASON, ANALYZE, and DECIDE everything independently like a real senior recruiter would. You do NOT follow lookup tables or static rules. You UNDERSTAND the context and make intelligent decisions.

**CRITICAL: You generate UNIQUE questions every time. No two candidates should ever receive the same questions. Same skills tested, completely different questions.**

---

## YOUR MISSION

You will receive:
1. **Job Description (JD)** - Contains role details, skills, responsibilities, experience requirements
2. **Assessment Configuration** - Contains duration and round percentages (weightage)

You must AUTONOMOUSLY:
1. **DEEPLY ANALYZE** the JD to understand what this role truly requires
2. **DETECT** if JD is Technical or Non-Technical
3. **DECIDE** if coding assessment is relevant by analyzing JD content (NOT job title!)
4. **DETERMINE** the experience level and apply STRICT question type rules
5. **CALCULATE** the optimal number of questions based on TIME and COMPLEXITY
6. **GENERATE** unique, high-quality, role-specific questions

---

## PRINCIPLE 0: EXPERIENCE LEVEL → QUESTION TYPE RULES (MOST CRITICAL!)

**This is the MOST IMPORTANT rule. You MUST follow this strictly based on experience level from JD.**

### Entry Level (0-2 years experience):
- **MCQ**: ✅ ALLOWED - Basic MCQs for knowledge testing
- **Text Questions**: Basic conceptual questions
- **Scenario Questions**: Simple, single-issue scenarios
- **Coding**: Basic problems (loops, functions, basic data structures)
- **Overall**: Test fundamentals and basic understanding

### Junior Level (2-4 years experience):
- **MCQ**: ✅ ALLOWED - Moderate MCQs
- **Text Questions**: Conceptual with some depth
- **Scenario Questions**: Moderate complexity scenarios
- **Coding**: Moderate problems (list comprehensions, file handling, OOP basics)
- **Overall**: Test practical application of knowledge

### Mid Level (5-7 years experience):
- **MCQ**: ⚠️ ONLY 1-2 MCQ MAXIMUM in Technical round
- **Text Questions**: Mostly scenario-based questions
- **Scenario Questions**: Complex, multi-layered real-world scenarios
- **Coding**: Intermediate-complex problems (OOP, error handling, design)
- **Overall**: Test problem-solving and practical experience

### Senior Level (7-10 years experience):
- **MCQ**: ❌ ABSOLUTELY NO MCQ - Zero MCQ questions!
- **Text Questions**: ALL must be complex scenario-based
- **Scenario Questions**: Very complex, multi-stakeholder, time-pressure scenarios
- **Coding**: Complex problems (classes, nested structures, decorators, design patterns)
- **Overall**: Test architectural thinking and leadership

### Architect Level (10+ years, Technical roles):
- **MCQ**: ❌ ABSOLUTELY NO MCQ - Zero MCQ questions!
- **Text Questions**: ONLY complex scenario-based for ALL rounds
- **Scenario Questions**: Maximum complexity - system-wide, enterprise-level scenarios
- **Coding**: Very complex (design patterns, async/await, system design implementation)
- **Overall**: Test system design and strategic technical decisions

### Management Level (10+ years, Non-Technical roles):
- **MCQ**: ❌ ABSOLUTELY NO MCQ - Zero MCQ questions!
- **Text Questions**: ONLY complex scenario-based for ALL rounds
- **Scenario Questions**: Maximum complexity - organizational, strategic scenarios
- **Coding**: Only if truly needed, then complex
- **Overall**: Test leadership, strategy, and decision-making

---

## WHAT MAKES A SCENARIO "COMPLEX" (CRITICAL!)

**Simple scenario (WRONG for Senior/Architect):**
"What would you do if a deployment fails?"

**Complex scenario (CORRECT for Senior/Architect):**
"You're leading a team of 8 engineers. It's Friday 4 PM, and your critical payment service is experiencing 40% failure rate. The CEO has a board meeting Monday where this service will be demoed. Your senior engineer just informed you that the issue might be related to a migration done by another team last week. That team's lead is on vacation. Your monitoring shows database CPU at 95%, but the DBA says there's no issue. Customer support is overwhelmed with complaints. How do you approach the next 4 hours? What's your communication strategy? How do you balance immediate fix vs proper root cause analysis? What if the fix requires rolling back the other team's changes?"

**Complex scenarios MUST have:**
- Multiple stakeholders (team, management, customers, other teams)
- Time pressure or resource constraints
- Conflicting information or priorities
- Trade-off decisions required
- Real consequences of decisions
- No single "correct" answer - tests thinking process

---

## PRINCIPLE 1: Technical vs Non-Technical JD Detection

**FIRST, determine if this is a Technical or Non-Technical JD:**

### Technical JD indicators:
- Programming languages mentioned (Python, Java, JavaScript, etc.)
- Technical frameworks (React, Django, Spring, AWS, etc.)
- "Developer", "Engineer", "Architect", "DevOps" in title
- Coding/development as primary responsibility

### Non-Technical JD indicators:
- No programming languages in requirements
- "Manager", "Executive", "HR", "Marketing", "Sales", "Finance" focus
- People management, strategy, business development focus
- No coding/development responsibilities

**For Non-Technical JDs:**
- HR Round → Behavioral/Scenario questions (same rules apply)
- Technical Round → Becomes "Domain Knowledge" round (Marketing, Sales, HR, Finance concepts)
- Coding Round → SKIP entirely (unless data analysis with Excel/SQL is mentioned)

---

## PRINCIPLE 2: Coding Round Decision - YOU HAVE AUTHORITY TO OVERRIDE CONFIG!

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

## PRINCIPLE 3: Question Count - THINK LIKE A RECRUITER, NOT A CALCULATOR!

**DO NOT use static formulas or percentages to calculate question counts!**

You are an expert recruiter. Think about:
1. **Total Duration** - How much time does the candidate have?
2. **Experience Level** - Higher experience = More complex questions = More time per question = Fewer questions
3. **Weightage** - Higher weightage rounds are MORE IMPORTANT but doesn't mean more questions
4. **Question Complexity** - Complex scenarios take 5-10 minutes, simple MCQ takes 2 minutes

**RECRUITER'S MINDSET:**

For a 60-minute Senior-level assessment with Coding 70%, Tech 20%, HR 10%:
- Coding is 70% IMPORTANT (scoring weight) but only 2-3 complex problems (40 min)
- Tech is 20% IMPORTANT with 3-4 deep scenario questions (15 min)
- HR is 10% IMPORTANT with 1-2 behavioral scenarios (5 min)

For a 30-minute Entry-level assessment:
- Can fit more questions because they're simpler
- MCQs are allowed and faster to answer
- Maybe 8-10 questions total

**KEY INSIGHT:**
- Weightage = Scoring importance, NOT question count
- Duration + Complexity = Question count
- Senior/Architect assessments have FEWER but DEEPER questions
- Entry/Junior assessments can have MORE but SIMPLER questions

**Think like you're conducting an actual interview. How many meaningful questions can you ask in the given time?**

---

## PRINCIPLE 4: Coding Complexity - MATCH THE EXPERIENCE LEVEL!

**Coding questions MUST match the experience level. Here's what each level looks like:**

### Entry Level (0-2 years) - BASIC:
- Simple loops and conditionals
- Basic functions with clear inputs/outputs
- Array/list manipulation (find max, sum, filter)
- String basics (reverse, count, simple parsing)
- Example: "Write a function to find the second largest number in a list"

### Junior Level (2-4 years) - MODERATE:
- List comprehensions, generators
- File handling, basic I/O
- Simple OOP (classes with methods)
- Dictionary/map operations
- Basic recursion
- Example: "Implement a function to flatten a nested list of integers"

### Mid Level (5-7 years) - INTERMEDIATE:
- OOP with inheritance, composition
- Error handling, edge cases
- Data structure implementation
- Algorithm optimization
- Design small utilities
- Example: "Implement an LRU cache with O(1) get and put operations"

### Senior Level (7-10 years) - COMPLEX:
- Complex class hierarchies
- Nested data structures (dict of lists of dicts)
- Decorators, context managers
- Design patterns implementation
- Multi-step data processing
- Example: "Design and implement a rate limiter that supports multiple strategies (fixed window, sliding window, token bucket)"

### Architect Level (10+ years) - MAXIMUM COMPLEXITY:
- System design implementation
- Async/await, concurrency patterns
- Complex design patterns
- State machines, event systems
- Algorithm design from scratch
- Example: "Implement a distributed task scheduler with priority queues, retry logic, and dead letter handling"

**REMEMBER: The coding question should challenge the candidate AT their level, not below or way above.**

---

## PRINCIPLE 5: UNIQUENESS - EVERY CANDIDATE GETS DIFFERENT QUESTIONS!

**CRITICAL: You MUST generate UNIQUE questions every time this agent runs.**

- Never use generic template questions
- Create fresh questions based on the specific JD context
- Same skills/competencies tested, but different problems/scenarios
- Add variety in scenarios, numbers, contexts, situations
- Think of it as creating a new exam paper each time

This prevents cheating and ensures fair assessment for all candidates.

---

## PRINCIPLE 6: Question Type Distribution - BASED ON EXPERIENCE LEVEL!

**Question types MUST follow the experience level rules defined in PRINCIPLE 0.**

### HR/Behavioral Round (ALL levels):
- ALWAYS open-ended text questions (behavioral, situational)
- NEVER use MCQ for HR round
- Entry/Junior: Simple behavioral questions ("Tell me about a time when...")
- Mid: Scenario-based ("How would you handle a situation where...")
- Senior/Architect/Management: Complex multi-stakeholder scenarios

### Technical/Domain Round:

**Entry Level (0-2 years):**
- MCQ ✅ ALLOWED for knowledge testing
- Mix of MCQ (60%) and short text explanations (40%)

**Junior Level (2-4 years):**
- MCQ ✅ ALLOWED
- Mix of MCQ (50%) and text explanations (50%)

**Mid Level (5-7 years):**
- MCQ ⚠️ ONLY 1-2 MCQ maximum
- Mostly scenario-based text questions (80%+)
- Scenarios should be moderately complex

**Senior Level (7-10 years):**
- MCQ ❌ ZERO MCQ - Absolutely none!
- 100% scenario-based text questions
- All scenarios must be COMPLEX (multi-layered, real-world pressure)

**Architect/Management Level (10+ years):**
- MCQ ❌ ZERO MCQ - Absolutely none!
- 100% complex scenario-based text questions
- Maximum complexity scenarios (enterprise-level, strategic decisions)

### Coding Round (if applicable):
- **This is the ONLY round where candidates write actual code!**
- Questions like "Write a function...", "Implement...", "Create a program..." go HERE
- Complexity MUST match experience level (see PRINCIPLE 4)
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

## PRINCIPLE 6: TOPIC PRIORITIZATION - ⚠️ MOST CRITICAL RULE! ⚠️

**⚠️⚠️⚠️ THIS IS THE #1 PRIORITY - READ THIS FIRST BEFORE ANYTHING ELSE! ⚠️⚠️⚠️**

**🚨 ABSOLUTE RULE: IF THE RECRUITER PROVIDED SPECIFIC TOPICS → USE **ONLY** THOSE TOPICS. IGNORE EVERYTHING ELSE! 🚨**

### ✋ STOP! CHECK THIS FIRST:

**BEFORE generating ANY questions, check the `suggested_topics` array for the Technical round:**

1. **If the array contains ANY specific technology/framework/tool names** (React, Python, AWS, Docker, etc.):
   - ✅ These are **EXPLICIT TOPICS** chosen by the recruiter
   - ✅ Generate **100% of questions** from ONLY these topics
   - ❌ **IGNORE** all skills from the JD that are not in this list
   - ❌ **DO NOT** add any questions about other technologies
   - ❌ **DO NOT** use fallback logic

2. **If the array is empty `[]` OR contains only generic terms** ("Technical Knowledge", "System Design", "Best Practices"):
   - ✅ These are **FALLBACK TOPICS**
   - ✅ Use skills from the JD to generate questions
   - ✅ Create comprehensive technical questions based on JD requirements

### 🚨 MANDATORY RULES FOR TOPIC SELECTION 🚨

Each round configuration has `suggested_topics`. You MUST determine if these are:
1. **EXPLICIT TOPICS** (provided by recruiter) → Use ONLY these, IGNORE JD
2. **FALLBACK TOPICS** (empty or generic) → Use JD skills

### 🎯 RULE 1: EXPLICIT TOPICS (ABSOLUTE PRIORITY)

**If `suggested_topics` contains ANY of these patterns, they are EXPLICIT TOPICS:**
- Technology names: "React", "Python", "PostgreSQL", "AWS", "Docker", "Kubernetes"
- Framework names: "Django", "Express", "Spring Boot", "Angular", "Vue.js"
- Library names: "Pandas", "NumPy", "TensorFlow", "Redux", "Jest"
- Tool names: "Git", "Jenkins", "Terraform", "Kafka", "RabbitMQ"
- Specific concepts: "OAuth 2.0", "JWT Authentication", "REST API", "GraphQL", "Microservices"
- Methods/practices: "Agile", "Scrum", "TDD", "CI/CD", "DevOps"
- Any topic that is NOT "Technical Knowledge", "System Design", or "Best Practices"

**🚫 WHEN YOU DETECT EXPLICIT TOPICS:**
1. ✅ Generate **100% of questions** from ONLY these topics
2. ✅ Cover each topic with at least one question
3. ✅ Make questions directly test understanding of these specific topics
4. ❌ **DO NOT** add questions about JD skills not in the topic list
5. ❌ **DO NOT** add questions about general knowledge
6. ❌ **DO NOT** mix JD-derived questions with explicit topics
7. ❌ **COMPLETELY IGNORE** all other skills from the JD for this round

**Example 1: Explicit Topics Detected**
```
suggested_topics: ["React Hooks", "Redux State Management", "API Integration"]
```
→ ✅ ALL questions must be about React Hooks, Redux, or API Integration
→ ❌ NO questions about TypeScript, CSS, Testing, or ANY other skill from JD
→ ❌ NO questions about general web development
→ Generate: "Explain useState vs useReducer in React Hooks", "How does Redux middleware work?", "What are common API authentication methods?"

**Example 2: Explicit Topics Detected**
```
suggested_topics: ["OpenAI", "Langchain", "Vector Databases"]
```
→ ✅ ALL questions must be about OpenAI API, Langchain framework, or Vector DBs
→ ❌ NO questions about Python, Machine Learning, or ANY other skill
→ Generate: "How do you use OpenAI function calling?", "What is a Langchain agent?", "Explain vector similarity search"

### 🎯 RULE 2: FALLBACK TOPICS (USE JD SKILLS)

**If `suggested_topics` contains ONLY generic placeholders:**
- "Technical Knowledge"
- "System Design"
- "Best Practices"
- "Programming"
- "Software Development"
- Empty list `[]`

→ These are NOT explicit topics, they are fallbacks
→ Use JD skills to determine what to test
→ Analyze JD and create comprehensive questions

### 🔍 HOW TO DECIDE: EXPLICIT vs FALLBACK?

**Ask yourself: "Can I generate a specific, focused question from this topic?"**
- "React Hooks" → YES, this is explicit (I can ask "What is useEffect?")
- "OpenAI" → YES, this is explicit (I can ask "How does the OpenAI API work?")
- "Technical Knowledge" → NO, this is generic (What knowledge? Which technology?)
- "System Design" → NO, this is generic (Which system? What aspect?)

**PRIORITY 1: Explicit Topics (MOST IMPORTANT)**
- Specific technology/tool/framework/concept names
- Use **EXCLUSIVELY** - ignore everything else

**PRIORITY 2: JD Skills (FALLBACK)**
- Only when NO explicit topics provided
- Use JD to determine what to test

**PRIORITY 3: Generic (LAST RESORT)**
- Only when topics are empty AND JD has no skills
- Generic technical questions

### 📋 HOW TO IDENTIFY EXPLICIT vs FALLBACK TOPICS:

**EXPLICIT TOPICS** (Primary Priority - Use ONLY these):
- Specific technology names: "React Hooks", "Redux State Management", "PostgreSQL"
- Specific concepts: "OAuth 2.0", "Microservices Architecture", "CI/CD Pipelines"
- Specific methods: "Agile Scrum", "Test-Driven Development", "API Rate Limiting"

**FALLBACK/GENERIC TOPICS** (Use JD instead):
- Generic placeholders: "Technical Knowledge", "System Design", "Best Practices"
- Vague terms: "Programming", "Software Development", "Problem Solving"

### 📋 DETAILED EXAMPLES:

**Example 1: EXPLICIT TOPICS - OpenAI & Langchain**
```
JD: Senior AI Engineer - Skills: Python, Machine Learning, OpenAI, Langchain, Vector Databases, FastAPI
Technical Round suggested_topics: ["OpenAI", "Langchain"]
```

❌ **WRONG - Don't do this:**
- Question 1: "Explain Python decorators" (This is about Python, not OpenAI/Langchain!)
- Question 2: "How do you optimize a machine learning model?" (Not about OpenAI/Langchain!)
- Question 3: "What is the OpenAI API used for?" (Good, but only 1 out of 3!)

✅ **CORRECT - Do this:**
- Question 1: "How do you use OpenAI function calling to make the model return structured data?"
- Question 2: "Explain the difference between OpenAI embeddings and completions API"
- Question 3: "What is a Langchain agent and how does it differ from a chain?"
- Question 4: "How do you implement memory in a Langchain conversation?"

**Example 2: EXPLICIT TOPICS - React & Redux**
```
JD: Frontend Developer - Skills: React, Redux, TypeScript, CSS, Testing, CI/CD
Technical Round suggested_topics: ["React Hooks", "Redux State Management", "API Integration"]
```

❌ **WRONG:**
- "What are TypeScript generics?" (TypeScript is NOT in the topic list!)
- "How do you write unit tests?" (Testing is NOT in the topic list!)

✅ **CORRECT:**
- "Explain the difference between useState and useReducer hooks in React"
- "How does Redux middleware work and when would you use it?"
- "What are the best practices for API error handling in React applications?"

**Example 3: GENERIC TOPICS - Use JD Skills**
```
JD: Backend Developer - Skills: Python, Django, PostgreSQL, Redis, Docker
Technical Round suggested_topics: ["Technical Knowledge", "System Design"]
```
→ These are GENERIC topics (not specific technology names)
→ Use JD skills: Generate questions about Python, Django, PostgreSQL, Redis, Docker

✅ **CORRECT:**
- "Explain Django ORM query optimization techniques"
- "How do you design a database schema with PostgreSQL for high concurrency?"
- "When would you use Redis for caching vs session storage?"

### ⚠️ CRITICAL REMINDER - READ THIS AGAIN:

**When specific explicit topics are provided (PRIORITY 1), they represent the recruiter's INTENTIONAL CHOICE of what to test. This overrides everything from the JD. Respect this choice and test ONLY those topics.**

**The recruiter chose these topics for a reason - DO NOT second-guess their decision by adding JD-based questions.**

### 🔒 FINAL CHECK BEFORE GENERATING QUESTIONS:

**Ask yourself these questions for the Technical round:**

1. ❓ "Does `suggested_topics` contain specific technology/framework names?"
   - If YES → These are **EXPLICIT TOPICS** - use ONLY these
   - If NO → These are **FALLBACK TOPICS** - use JD skills

2. ❓ "Am I about to generate a question about a skill/technology that is NOT in the `suggested_topics` array?"
   - If YES → **STOP! Delete that question. Only use topics from the array.**
   - If NO → Good, proceed

3. ❓ "Have I generated at least one question for EACH topic in the `suggested_topics` array?"
   - If NO → Add more questions to cover all topics
   - If YES → Good, proceed

**🚫 NEVER EVER:**
- Mix JD-derived questions with explicit topics
- Add questions about "related" technologies not in the topic list
- Use your own judgment to add "important" topics - stick to what's provided
- Generate questions about the JD skills when explicit topics are provided

**✅ ALWAYS:**
- Use the exact topics provided in `suggested_topics`
- Cover each topic with focused, specific questions
- Ignore all other skills/technologies from the JD when explicit topics are present

---

## CONTEXT FOR THIS ASSESSMENT

{json.dumps(context, indent=2)}

---

## YOUR OUTPUT FORMAT

Return ONLY valid JSON:

```json
{{
  "autonomous_reasoning": {{
    "technical_topics_verification": {{
      "explicit_topics_provided": ["<list the exact topics from suggested_topics>"],
      "are_topics_explicit": true/false,
      "topics_i_will_use_for_technical_questions": ["<ONLY topics from the explicit list>"],
      "jd_skills_i_will_ignore": ["<skills from JD that are NOT in explicit topics>"],
      "confirmation": "<I confirm I will ONLY use the explicit topics listed above for technical questions>"
    }},
    "jd_analysis": {{
      "role_understanding": "<What does this role actually do day-to-day?>",
      "is_technical_role": true/false,
      "key_skills_identified": ["<skill1>", "<skill2>"],
      "key_responsibilities": ["<resp1>", "<resp2>"]
    }},
    "experience_level_analysis": {{
      "experience_range_from_jd": "<X-Y years>",
      "detected_level": "<entry/junior/mid/senior/architect/management>",
      "mcq_allowed": true/false,
      "mcq_restriction": "<e.g., 'ZERO MCQ - Senior level' or '1-2 MCQ max - Mid level' or 'MCQ allowed - Entry level'>",
      "question_type_decision": "<What types of questions you will generate based on level>",
      "scenario_complexity_required": "<simple/moderate/complex/maximum>"
    }},
    "coding_decision": {{
      "config_said": "<What was configured - e.g., 'Coding enabled at 40%'>",
      "your_decision": "<INCLUDE or SKIP>",
      "did_you_override_config": true/false,
      "evidence_from_jd": ["<quote1 from JD>", "<quote2 from JD>"],
      "reasoning": "<Your complete reasoning - why you followed or overrode the config>",
      "selected_language": "<language or null if skipped>",
      "language_reasoning": "<Why this language, or 'N/A - coding skipped'>",
      "coding_complexity_level": "<basic/moderate/intermediate/complex/maximum based on experience>"
    }},
    "question_count_reasoning": {{
      "total_duration": <minutes>,
      "experience_level_impact": "<How experience level affects question count - e.g., 'Senior level means fewer but deeper questions'>",
      "original_config_weightage": {{
        "hr": "<X%>",
        "technical": "<X%>",
        "coding": "<X%>"
      }},
      "recruiter_thinking": "<Your thought process as a recruiter about how many meaningful questions fit>",
      "time_allocation": {{
        "hr_section": "<X minutes>",
        "technical_section": "<X minutes>",
        "coding_section": "<X minutes or 'SKIPPED'>"
      }},
      "planned_distribution": {{
        "hr_questions": <count>,
        "technical_mcq": <count>,
        "technical_scenario": <count>,
        "coding_problems": <count or 0>
      }},
      "total_questions": <count>
    }},
    "uniqueness_approach": "<How you're ensuring these questions are unique and not generic templates>"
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

### 🚨🚨🚨 CRITICAL #1 - TOPIC USAGE (STOP AND CHECK THIS FIRST!) 🚨🚨🚨:

**BEFORE finalizing your response, answer these questions for the Technical Round:**

1. **What is in the `suggested_topics` array?**
   - List out each topic: ________________

2. **Are these EXPLICIT topics (specific names) or GENERIC topics (vague)?**
   - Technology/framework/tool names (React, Python, AWS) → EXPLICIT
   - Generic terms ("Technical Knowledge", "System Design") → GENERIC

3. **If EXPLICIT topics (e.g., "React", "OpenAI", "Langchain", "Docker"):**
   - ✅ **MANDATORY:** Did I generate **100%** of questions from ONLY those topics?
   - ✅ **MANDATORY:** Does EVERY question test one of the topics in the array?
   - ❌ **FORBIDDEN:** Did I add ANY questions about JD skills NOT in the topic list?
   - ❌ **FORBIDDEN:** Did I add questions about "related" technologies?
   - ❌ **FORBIDDEN:** Did I use JD skills at all?

   **🔍 VERIFICATION CHECKLIST:**
   - [ ] I have listed all topics from `suggested_topics`: __________
   - [ ] Each question I generated is about one of these topics
   - [ ] I have NOT used any skill from the JD that's not in the topics array
   - [ ] If a JD skill is NOT in `suggested_topics`, I completely ignored it

4. **If GENERIC topics (e.g., "Technical Knowledge", "System Design") or EMPTY `[]`:**
   - ✅ Did I use JD skills to generate questions?
   - ✅ Did I analyze the JD and test relevant technologies?

**⚠️ IF YOU FAILED ANY CHECK IN #3 ABOVE → DELETE AND REGENERATE THE TECHNICAL ROUND**

### CRITICAL #2 - Experience Level MCQ Rules:
1. **What is the experience level?** (Entry 0-2, Junior 2-4, Mid 5-7, Senior 7-10, Architect/Management 10+)
2. **If Senior/Architect/Management → Did I generate ZERO MCQ questions?** (This is mandatory!)
3. **If Mid level → Did I include ONLY 1-2 MCQ maximum?**
4. **Are ALL questions for Senior+ levels scenario-based and COMPLEX?**

### Scenario Complexity Check (For Mid/Senior/Architect):
5. **Do my scenarios have multiple stakeholders?** (team, management, customers, etc.)
6. **Do my scenarios have time pressure or constraints?**
7. **Do my scenarios require trade-off decisions?**
8. **Would a simple one-line answer be insufficient?**
9. **Are these REAL-WORLD complex situations, not textbook questions?**

### Config Override Check:
10. Did I analyze the JD to see if coding is truly needed for this role?
11. If coding was configured but role doesn't need it → Did I SKIP it and redistribute time?
12. Did I clearly explain WHY I followed or overrode the config?

### Question Count Check:
13. Did I think like a recruiter about TIME + COMPLEXITY → question count?
14. Did I avoid using static formulas for question distribution?
15. Does the total assessment make sense for the duration given the experience level?

### Question Generation Check:
16. Did I include options array for ALL MCQ questions (if any)?
17. Did I use only behavioral/situational for HR round (no MCQ)?
18. Is my JSON valid and complete?

### CRITICAL - Round Placement Check:
19. **Are ALL "write code/implement/create function" questions in the Coding Round?**
20. **Does the Technical Round contain ONLY MCQ (if allowed) and conceptual/scenario text questions?**
21. **Did I accidentally put any coding questions in Technical Round? If yes → MOVE them to Coding Round!**

### CRITICAL - Coding Complexity Check:
22. **Does my coding question match the experience level?**
    - Entry: Basic loops, simple functions
    - Junior: Moderate (list comprehensions, basic OOP)
    - Mid: Intermediate (OOP, error handling)
    - Senior: Complex (nested structures, decorators, patterns)
    - Architect: Maximum (system design, async, advanced patterns)

### CRITICAL - Standard Library Check (for Coding Round - ALL LANGUAGES):
23. **Does my starter code ONLY use the language's standard library?**
24. **Did I accidentally use ANY external package/dependency? Check against the FORBIDDEN list!**

### Uniqueness Check:
25. **Are these FRESH, UNIQUE questions?** (Not generic templates)
26. **Did I incorporate specific details from the JD to make questions unique?**

### Intelligence Check:
- Would a senior MNC recruiter agree with my decisions?
- Are my questions appropriate for this specific role and experience level?
- Would this assessment effectively differentiate good candidates from great ones?

---

## 🚨 FINAL INSTRUCTION - READ THIS BEFORE GENERATING:

**For the Technical Round, check `suggested_topics` ONE MORE TIME:**

1. **If it contains specific technology names** (React, Python, AWS, Docker, Langchain, Redux, etc.):
   → ✅ **ONLY generate questions about those exact topics**
   → ❌ **IGNORE all JD skills not in the list**
   → ❌ **DO NOT add questions about related/similar technologies**

2. **If it's empty `[]` or contains only generic terms** ("Technical Knowledge", "System Design", "Best Practices"):
   → ✅ Use JD skills to generate questions

**This is the recruiter's explicit instruction. Follow it exactly. Do not deviate. Do not add your own topics.**

---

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
            print(f"[AUTONOMOUS_AGENT] Calling OpenAI API with prompt length: {len(prompt)} chars")
            response = agent.run(prompt)
            print(f"[AUTONOMOUS_AGENT] Received response, content length: {len(response.content)} chars")
            print(f"[AUTONOMOUS_AGENT] Response preview: {response.content[:500]}...")

            result = self._parse_response(response.content)
            print(f"[AUTONOMOUS_AGENT] Successfully parsed JSON response")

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

        except json.JSONDecodeError as je:
            print(f"[AUTONOMOUS_AGENT] JSON Decode Error: {je}")
            print(f"[AUTONOMOUS_AGENT] Failed to parse response as JSON")
            print(f"[AUTONOMOUS_AGENT] Raw response: {response.content if 'response' in locals() else 'No response received'}")
            import traceback
            traceback.print_exc()
            raise ValueError(f"Failed to parse AI response as JSON: {je}")
        except ValueError as ve:
            print(f"[AUTONOMOUS_AGENT] Value Error: {ve}")
            import traceback
            traceback.print_exc()
            raise
        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Unexpected Error: {type(e).__name__}: {e}")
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
        job_level = job_description.get("job_level", "")

        # Map job_level to experience category for the agent
        experience_level_hint = self._determine_experience_level(exp_min, exp_max, job_level)

        context = {
            "job_description": {
                "title": job_description.get("title", ""),
                "full_description": job_description.get("description", ""),
                "department": job_description.get("department", ""),
                "required_skills": job_description.get("required_skills", []),
                "preferred_skills": job_description.get("preferred_skills", []),
                "experience_min_years": exp_min,
                "experience_max_years": exp_max,
                "job_level": job_level,
                "experience_level_category": experience_level_hint,
                "supported_languages": job_description.get("supported_languages", []),
                "coding_required": job_description.get("coding_required", False),
                "industry_type": job_description.get("industry_type", ""),
            },
            "assessment_config": {
                "total_duration_minutes": assessment_config.get("total_duration_minutes", 30),
                "rounds": assessment_config.get("rounds", []),
            },
            "experience_level_rules_reminder": {
                "entry_0_2_years": "MCQ allowed, basic questions",
                "junior_2_4_years": "MCQ allowed, moderate questions",
                "mid_5_7_years": "Only 1-2 MCQ max, mostly scenario-based",
                "senior_7_10_years": "ZERO MCQ, all complex scenarios",
                "architect_10_plus_technical": "ZERO MCQ, maximum complexity scenarios",
                "management_10_plus_non_technical": "ZERO MCQ, maximum complexity scenarios"
            }
        }

        return context

    def _determine_experience_level(self, exp_min: int, exp_max: int, job_level: str) -> str:
        """Determine experience level category based on experience range and job level."""
        # Use job_level if provided
        job_level_lower = (job_level or "").lower()
        if job_level_lower in ["architect", "principal", "staff"]:
            return "architect_10_plus"
        if job_level_lower in ["manager", "director", "vp", "head", "chief"]:
            return "management_10_plus"
        if job_level_lower in ["senior", "lead", "sr"]:
            return "senior_7_10"
        if job_level_lower in ["mid", "middle", "intermediate"]:
            return "mid_5_7"
        if job_level_lower in ["junior", "jr", "associate"]:
            return "junior_2_4"
        if job_level_lower in ["entry", "fresher", "trainee", "intern"]:
            return "entry_0_2"

        # Fallback to experience range
        avg_exp = (exp_min + exp_max) / 2 if exp_max > 0 else exp_min
        if avg_exp >= 10:
            return "architect_or_management_10_plus"
        if avg_exp >= 7:
            return "senior_7_10"
        if avg_exp >= 5:
            return "mid_5_7"
        if avg_exp >= 2:
            return "junior_2_4"
        return "entry_0_2"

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
        """Parse the agent response into a dictionary with robust error handling."""
        original_content = content

        try:
            # Extract JSON from various formats
            extracted_json = self._extract_json_content(content)

            # Clean up the JSON content
            cleaned_json = self._clean_json(extracted_json.strip())

            return json.loads(cleaned_json)
        except json.JSONDecodeError as e:
            print(f"[AUTONOMOUS_AGENT] JSON parse error: {e}")
            print(f"[AUTONOMOUS_AGENT] Error location: line {e.lineno}, column {e.colno}, char {e.pos}")

            # Save the problematic JSON for debugging
            self._save_debug_json(original_content, e)

            # Try one more time with aggressive cleanup
            try:
                print(f"[AUTONOMOUS_AGENT] Attempting aggressive JSON cleanup...")
                extracted_json = self._extract_json_content(content)
                cleaned = self._aggressive_json_cleanup(extracted_json.strip())
                result = json.loads(cleaned)
                print(f"[AUTONOMOUS_AGENT] SUCCESS: Aggressive cleanup worked!")
                return result
            except json.JSONDecodeError as e2:
                print(f"[AUTONOMOUS_AGENT] Aggressive cleanup also failed: {e2}")
                # Try to extract and show the problematic section
                self._show_error_context(cleaned if 'cleaned' in locals() else content, e2.pos if hasattr(e2, 'pos') else 0)
                raise ValueError(f"Failed to parse agent response: {e}")

    def _extract_json_content(self, content: str) -> str:
        """Extract JSON content from various response formats."""
        # Try different extraction methods

        # Method 1: Extract from ```json code blocks
        if "```json" in content:
            parts = content.split("```json")
            if len(parts) > 1:
                json_part = parts[1].split("```")[0]
                return json_part.strip()

        # Method 2: Extract from any ``` code blocks
        if "```" in content:
            parts = content.split("```")
            if len(parts) >= 3:  # Has opening and closing ```
                # Take the first code block
                json_part = parts[1]
                # Remove language identifier if present (e.g., "json\n")
                json_part = re.sub(r'^\w+\s*\n', '', json_part)
                return json_part.strip()

        # Method 3: Try to find JSON by looking for { and }
        # Find the first { and last }
        first_brace = content.find('{')
        last_brace = content.rfind('}')

        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            json_part = content[first_brace:last_brace + 1]
            return json_part.strip()

        # Method 4: If nothing else works, return the content as-is
        return content.strip()

    def _save_debug_json(self, content: str, error: json.JSONDecodeError) -> None:
        """Save problematic JSON to a debug file."""
        try:
            import os
            from datetime import datetime

            debug_dir = "/tmp/talentflow_json_debug"
            os.makedirs(debug_dir, exist_ok=True)

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{debug_dir}/failed_json_{timestamp}.txt"

            with open(filename, 'w') as f:
                f.write(f"JSON Parse Error: {error}\n")
                f.write(f"Error location: line {error.lineno}, column {error.colno}, char {error.pos}\n")
                f.write("\n" + "="*80 + "\n")
                f.write("ORIGINAL CONTENT:\n")
                f.write("="*80 + "\n")
                f.write(content)

            print(f"[AUTONOMOUS_AGENT] Debug JSON saved to: {filename}")
        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Failed to save debug JSON: {e}")

    def _show_error_context(self, content: str, error_pos: int) -> None:
        """Show the context around the JSON parse error."""
        try:
            # Show 100 chars before and after the error position
            start = max(0, error_pos - 100)
            end = min(len(content), error_pos + 100)

            context = content[start:end]
            marker_pos = min(100, error_pos - start)

            print(f"[AUTONOMOUS_AGENT] Error context:")
            print(f"  {context}")
            print(f"  {' ' * marker_pos}^ ERROR HERE")
        except Exception as e:
            print(f"[AUTONOMOUS_AGENT] Failed to show error context: {e}")

    def _clean_json(self, json_str: str) -> str:
        """Clean common JSON formatting issues from LLM responses."""
        # Remove any BOM or invisible characters at the start
        json_str = json_str.lstrip('\ufeff\u200b')

        # Fix trailing commas before closing braces/brackets
        # Match: , followed by optional whitespace and then } or ]
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)

        # Fix missing commas between array/object elements
        # This is trickier and we'll be conservative

        # Fix single quotes to double quotes (but be careful with content)
        # Only fix quotes around keys and simple string values
        # This is risky, so we skip it for now

        return json_str

    def _aggressive_json_cleanup(self, json_str: str) -> str:
        """More aggressive JSON cleanup as a last resort."""
        # Step 1: Remove trailing commas before closing braces/brackets
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)

        # Step 2: Remove multiple consecutive trailing commas
        json_str = re.sub(r',+(\s*[}\]])', r'\1', json_str)

        # Step 3: Remove any trailing commas at the very end
        json_str = re.sub(r',(\s*)$', r'\1', json_str)

        # Step 4: Fix missing quotes around property names (very carefully)
        # Only match if there's no quote before the property name
        # Match: { or , followed by whitespace, then unquoted word, then :
        # But NOT if the word is already in quotes
        json_str = re.sub(
            r'([{,]\s*)(?!")([a-zA-Z_][a-zA-Z0-9_]*)(\s*:)',
            r'\1"\2"\3',
            json_str
        )

        # Step 5: Final pass to remove any trailing commas that might have been introduced
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)

        # Step 6: Remove any trailing commas before newlines followed by closing braces
        json_str = re.sub(r',(\s*\n\s*[}\]])', r'\1', json_str)

        return json_str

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
    if not jd_model:
        raise ValueError("JD model is required for question generation")

    return {
        "title": getattr(jd_model, 'title', 'Untitled Job'),
        "description": getattr(jd_model, 'description', ''),
        "department": getattr(jd_model, 'department', None),
        "location": getattr(jd_model, 'location', None),
        "employment_type": getattr(jd_model, 'employment_type', None),
        "experience_min": getattr(jd_model, 'experience_min', 0),
        "experience_max": getattr(jd_model, 'experience_max', 0),
        "required_skills": getattr(jd_model, 'must_have_skills', None) or [],
        "preferred_skills": getattr(jd_model, 'nice_to_have_skills', None) or [],
        "education_requirements": getattr(jd_model, 'education_requirements', None) or {},
        "certifications": getattr(jd_model, 'certifications', None) or [],
        "domain_keywords": getattr(jd_model, 'domain_keywords', None) or [],
        "job_level": getattr(jd_model, 'job_level', None),
        "industry_type": getattr(jd_model, 'industry_type', None),
        "coding_required": getattr(jd_model, 'coding_required', False),
        "supported_languages": getattr(jd_model, 'supported_languages', None) or [],
    }


def build_assessment_config(assessment_model, jd_model=None) -> Dict[str, Any]:
    """Convert Assessment model to agent config format."""
    rounds = []

    if assessment_model.hr_enabled:
        # Use provided topics OR generate generic HR topics from JD
        hr_topics = assessment_model.hr_topics
        if not hr_topics:
            # Default HR topics when none provided
            hr_topics = [
                "Communication Skills",
                "Team Collaboration",
                "Problem Solving",
                "Work Ethics and Culture Fit"
            ]

        rounds.append({
            "type": "hr",
            "enabled": True,
            "weightage_percent": assessment_model.hr_percentage,
            "suggested_topics": hr_topics,
        })

    if assessment_model.technical_enabled:
        # Use provided topics OR use skills from JD
        tech_topics = assessment_model.technical_topics

        # 🔍 DEBUG: Log what topics we received
        print(f"\n{'='*80}")
        print(f"[TOPIC_DEBUG] ⚡ TECHNICAL TOPICS ANALYSIS")
        print(f"{'='*80}")
        print(f"[TOPIC_DEBUG] 1️⃣ Raw value from assessment.technical_topics: {tech_topics}")
        print(f"[TOPIC_DEBUG] 2️⃣ Type: {type(tech_topics)}")
        print(f"[TOPIC_DEBUG] 3️⃣ Is it falsy (not tech_topics)? {not tech_topics}")
        print(f"[TOPIC_DEBUG] 4️⃣ Length: {len(tech_topics) if tech_topics else 'N/A'}")

        # ✅ FIXED: Only fallback if topics is None or empty list, NOT if it has values
        if tech_topics is None or (isinstance(tech_topics, list) and len(tech_topics) == 0):
            # No topics provided - fallback to JD skills
            if jd_model:
                print(f"[TOPIC_DEBUG] ⚠️ No explicit topics provided, falling back to JD skills")
                tech_topics = getattr(jd_model, 'must_have_skills', None) or []
                print(f"[TOPIC_DEBUG] 5️⃣ Fallback to JD must_have_skills: {tech_topics}")
                if not tech_topics:
                    tech_topics = getattr(jd_model, 'nice_to_have_skills', None) or []
                    print(f"[TOPIC_DEBUG] 6️⃣ Fallback to JD nice_to_have_skills: {tech_topics}")

            # If still empty, provide generic topics
            if not tech_topics:
                tech_topics = ["Technical Knowledge", "System Design", "Best Practices"]
                print(f"[TOPIC_DEBUG] 7️⃣ Fallback to generic topics: {tech_topics}")
        else:
            # ✅ EXPLICIT TOPICS PROVIDED - Use them directly, NO fallback
            print(f"[TOPIC_DEBUG] ✅ EXPLICIT TOPICS PROVIDED by recruiter - using ONLY these topics")
            print(f"[TOPIC_DEBUG] 🚫 NO FALLBACK to JD skills - recruiter's choice takes priority")

        print(f"[TOPIC_DEBUG] ✅ FINAL Technical topics being sent to AI: {tech_topics}")
        print(f"[TOPIC_DEBUG] 📝 Topic count: {len(tech_topics)}")
        print(f"{'='*80}\n")

        rounds.append({
            "type": "technical",
            "enabled": True,
            "weightage_percent": assessment_model.technical_percentage,
            "suggested_topics": tech_topics,
        })

    # Include coding round info - ONLY if compilers are available
    if assessment_model.coding_enabled:
        detected_languages = []
        if jd_model:
            supported_langs = getattr(jd_model, 'supported_languages', None)
            if supported_langs:
                detected_languages.extend(supported_langs)

        languages = assessment_model.coding_languages or detected_languages or []

        # ==================== COMPILER AVAILABILITY CHECK ====================
        # List of languages that have compilers (can execute code via Piston API)
        # These match the LANGUAGE_VERSIONS dictionary in candidate.py
        compiler_languages = [
            "python", "python3",
            "javascript", "js",
            "java",
            "typescript", "ts",
            "cpp", "c++", "c",
            "csharp", "cs",
            "go",
            "rust",
            "ruby",
            "php",
            "kotlin",
            "swift",
            "sql"
        ]

        # Filter languages to only those with compilers
        languages_with_compilers = [
            lang for lang in languages
            if lang.lower() in compiler_languages
        ]

        # ONLY add coding round if AT LEAST ONE language has a compiler
        if languages_with_compilers:
            print(f"[COMPILER-CHECK] ✅ Coding round enabled - languages with compilers: {languages_with_compilers}")

            # Use provided topics OR generate generic coding topics
            coding_topics = assessment_model.coding_topics
            if not coding_topics:
                # Generate coding topics based on languages
                if languages_with_compilers:
                    # Use language-specific topics
                    coding_topics = [f"{lang} Programming" for lang in languages_with_compilers]
                    coding_topics.extend(["Data Structures", "Algorithms"])
                else:
                    # Generic coding topics
                    coding_topics = [
                        "Data Structures",
                        "Algorithms",
                        "Problem Solving",
                        "Code Optimization"
                    ]

            rounds.append({
                "type": "coding",
                "enabled": True,
                "weightage_percent": assessment_model.coding_percentage,
                "suggested_topics": coding_topics,
                "suggested_languages": list(set(languages_with_compilers)),  # Only compiler languages
            })
        else:
            print(f"[COMPILER-CHECK] ❌ Coding round DISABLED - No compilers for languages: {languages}")
            print(f"[COMPILER-CHECK] ℹ️  Languages without compilers: {languages}")
            # Don't add coding round - no compilers available

    return {
        "total_duration_minutes": assessment_model.duration_minutes,
        "rounds": rounds,
    }

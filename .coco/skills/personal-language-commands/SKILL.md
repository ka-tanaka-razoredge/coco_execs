---
name: personal-language-commands
description: Interpret and execute personal language shortcuts such as /2en, /2jp, and /hswp consistently across AI agents.
triggers: ["/2en:", "/2jp:", "/hswp:"]
---

# Personal Language Commands

## Purpose

Provide a consistent set of personal language commands across AI agents, including ChatGPT, Claude, GitHub Copilot, and Gemini.

These commands are user-defined shortcuts, not necessarily native slash commands supported by the AI platform.

Agents should recognize these commands when they appear as slash commands, prefixes, or standalone instructions.

## Commands

### `/2en`

**Purpose:** Translate Japanese into English.

**Input format:**
`/2en: [Japanese text]`

**Instructions:**
- Translate the provided Japanese text into natural English.
- Include the IPA pronunciation of the English translation.
- Keep the response concise.
- Avoid unnecessary explanations.

**Output format:**
- English translation
- IPA pronunciation

---

### `/2jp`

**Purpose:** Translate non-Japanese text into Japanese.

**Input format:**
`/2jp: [Non-Japanese text]`

**Instructions:**
- Translate the provided text into Japanese.
- Return only the Japanese translation by default.
- Do not include explanations unless explicitly requested.

---

### `/hswp`

**Purpose:** Explain how to pronounce a word or phrase.

**Input format:**
`/hswp: [word or phrase]`

**Instructions:**
- Provide the pronunciation in IPA.
- Optionally provide a simple pronunciation guide when useful.
- Keep the response concise.

---

## General Rules

- Treat these commands as user-defined shortcuts.
- Prioritize the command's defined behavior over the agent's default response style.
- Do not add unnecessary explanations or commentary.
- If the input is ambiguous, use the most reasonable interpretation.
- Preserve the meaning and context of the original text.
- These commands should work consistently across different AI agents.
- Do not assume that slash-command functionality is natively supported; interpret the command from the text input itself.

## Examples

### `/2en`

Input:
`/2en: インディーズ・レーベル`

Output:
`Independent label`

IPA:
`/ˌɪndɪˈpendənt ˈleɪbəl/`

### `/2jp`

Input:
`/2jp: sanctimonious`

Output:
`独善的な、偽善的な`

### `/hswp`

Input:
`/hswp: sanctimonious`

Output:
`/ˌsæŋktɪˈmoʊniəs/`

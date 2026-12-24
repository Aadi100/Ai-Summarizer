---
name: prompt-optimizer
description: Cuts the tokens a prompt, system prompt, agent setup or conversation uses while keeping output quality, and proves it with before/after token counts and a quality check. Use when the user asks to optimize, compress, shorten, slim down or make a prompt cheaper or faster, reduce token usage or API cost, audit a system prompt, or check that a shorter prompt still works. Basic mode rewrites one prompt; advanced mode audits a whole setup (caching layout, output length, reasoning verbosity, examples, context, model choice) and A/B tests the result. Works with any model or provider.
license: MIT
metadata:
  version: "0.6.0"
  author: promptslim
---

# Prompt optimizer

Goal: fewest tokens for the same result. Quality is the constraint, tokens are the target. Never trade one hard requirement for brevity.

Pick the mode:
- **Basic** (default): one prompt, quick rewrite, before/after counts.
- **Advanced**: the user says advanced/audit/full report, or gives a system prompt for an app, an agent setup, a long prompt (over ~1,500 tokens), or asks about cost at volume.

`scripts/promptslim.py` (Python 3, no dependencies) does counting, safe rewrites, the preservation check and the analysis. Use it when you can run code; otherwise do the same steps by hand.

## Basic mode

1. **Count.** `python3 scripts/promptslim.py count prompt.txt`. The estimate is tuned to OpenAI's o200k tokenizer (about 3% off on English); other models' tokenizers differ, so call it an estimate unless you used the target model's own counter.
2. **Safe pass.** `python3 scripts/promptslim.py optimize prompt.txt --level safe --diff` removes filler, wordy phrases, repeats. `--level aggressive` also drops intensifiers, bold markers, rules and minifies JSON examples.
3. **Your rewrite.** Then compress further yourself, following [Compression rules](#compression-rules).
4. **Check.** Save your version and run `python3 scripts/promptslim.py check original.txt optimized.txt`. Any `missing` item is a failure: put it back. Read each warning and fix real losses.
5. **Answer** in this shape:
   - the optimized prompt in one code block
   - `Tokens: 412 -> 236 (-43%, estimate)`
   - 2-5 bullets: what was cut and why it's safe
   - anything you were unsure about, phrased as a question

## Compression rules

Keep exactly:
- every instruction, constraint, exception, condition and edge case
- every "not", "never", "only", "unless", "except" and its scope
- facts, names, numbers, units, URLs, placeholders (`{var}`, `{{var}}`), tags, code, JSON, quoted strings
- output format, labels and examples' format (wording inside examples may shrink if labels stay identical)
- the prompt's language and tone requirements

Cut:
- politeness, preambles, sign-offs ("please", "I would like you to", "thank you")
- restated or duplicated rules: merge into one sentence
- hedges and intensifiers ("really", "basically", "it is important to note that")
- role paragraphs: one line, keep only details that change answers
- explanations the model doesn't need to act
- decorative formatting: bold, rules, nested headings

Prefer:
- short imperative sentences; lists over prose for parallel rules
- one clear example over many similar ones (2-3 varied examples is usually enough)
- `key: value` lines over full sentences for settings
- calm wording over ALL CAPS (heavy emphasis can make models over-apply a rule)

Never: add new instructions, answer the prompt, change meaning to save a token, delete data or documents the prompt works on.

## Advanced mode

1. **Find.** For a whole project, `python3 scripts/promptslim.py scan .` lists every prompt (instruction files loaded each session, prompt files, prompt strings in Python/JS/TS) with tokens and main levers, largest first.
2. **Analyze.** `python3 scripts/promptslim.py analyze prompt.txt --provider anthropic|openai|gemini|other --report report.md` (add `--calls-per-day N --price-in X --price-out Y` for dollar estimates; prices per 1M tokens). Without the script, walk the checklist in [references/advanced-checklist.md](references/advanced-checklist.md).
3. **Apply levers in this order** (biggest, safest first). Details and sources: [references/techniques.md](references/techniques.md).
   1. **Caching layout**: stable text first (role, rules, tools, examples, reference docs), changing text last (dates, user data, `{placeholders}`, the question). Turn on the provider's prompt caching. Documents go before the question.
   2. **Output shape**: state exact length and format; output tokens cost several times input tokens. Replace "detailed / comprehensive" with the detail the reader uses.
   3. **Reasoning verbosity**: drop "think step by step / explain your reasoning" when the reader doesn't need it; use the model's reasoning or effort setting, or ask for terse drafts.
   4. **Compression**: Basic mode on the whole prompt; merge near-duplicate rules; delete tool lists that repeat the tool definitions the model already receives.
   5. **Examples**: keep the 2-3 most different.
   6. **Context**: send only what the task needs; retrieve big documents in parts; summarize old chat turns; trim tool outputs.
   7. **Model choice**: easy, checkable tasks may run on a smaller model or lower effort. Suggest it; switch only after the A/B test.
4. **Quality guard.** Run the A/B test in [references/ab-testing.md](references/ab-testing.md) on 5-20 real inputs. Accept a change only if checks don't regress and the judge prefers the original in no more than 5% of cases more than the optimized one. If you cannot run the target model, say so and mark the result "not A/B tested".
5. **Report** with [assets/report-template.md](assets/report-template.md): before/after tokens per call, the changes, the guard result, estimated savings at their volume, and what still needs real usage data.

## Conversations and agents

When the user wants their own chats or agents to use fewer tokens:
- start a fresh chat per task; carry over a 5-line summary, not the whole history
- keep system prompts and tool lists fixed during a session so caching keeps working
- ask for the answer only, in a stated length
- put long files in once and refer back to them; don't paste them again
- give subagents narrow jobs and have them return short results

## Honesty rules

- Say whether counts are exact (provider tokenizer) or estimated.
- "No quality loss" means "passed the checks and A/B test on these inputs", never a guarantee.
- If a cut is risky (removes an example, changes format), offer it separately as optional.

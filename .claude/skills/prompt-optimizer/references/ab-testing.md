# A/B quality guard

Use this before accepting any rewrite beyond filler removal.

## 1. Test inputs
5-20 realistic inputs, including the hardest and the weirdest you know. Ask the user for real ones; otherwise write them and say so. Optional checks per case: must contain, must not contain, valid JSON, one of a label set, max words.

File format (JSONL, one per line):
```json
{"input": "I was charged twice", "checks": {"one_of": ["billing", "technical", "account", "other"]}}
{"vars": {"invoice_text": "..."}, "checks": {"json": true, "json_keys": ["total"]}}
```
If the prompt has `{placeholders}`, fill them from `vars` (`{input}` takes `input`). Otherwise the prompt is the system prompt and `input` is the user message.

## 2. Run both prompts
Run original and optimized on every input with the target model and settings. Record output text and output token counts: a shorter prompt that causes longer answers can cost more.

- With the promptslim package: `promptslim guard original.txt optimized.txt --cases cases.jsonl --model provider:model`
- Inside an agent that can call the target model: call it twice per input.
- If you can only answer as yourself (not the target model), say the test is a simulation and weaker evidence.

## 3. Judge
For each input, compare the two outputs against the ORIGINAL prompt's instructions. Judge twice with A/B order swapped; if the two verdicts disagree, count a tie (removes position bias). Don't prefer longer answers unless the instructions ask for detail.

## 4. Decide
Accept when all hold:
- deterministic checks pass at least as often as with the original
- optimized win rate (wins + ties/2) / cases >= 0.45 (tolerance 0.05)
- preservation check passes (no lost placeholders, numbers, URLs, quotes, code, tags)
- total tokens (input + output) went down

Otherwise reject, look at the losing cases, restore what was lost, and test again. With fewer than ~10 cases, call the result indicative, not conclusive.

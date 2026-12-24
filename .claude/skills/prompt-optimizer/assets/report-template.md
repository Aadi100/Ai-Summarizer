# Prompt optimization report: <name>

**Result:** <tokens before> -> <tokens after> per call (<-X%>), counted with <tokenizer | estimate>.
**Quality:** <A/B: N cases, win rate W, checks A% vs B% | preservation check only | not tested>.
**At your volume:** <calls/day> x <saved tokens> = <$/day, $/month> (cache-rate tokens priced separately).

## Changes
| # | Change | Tokens saved/call | Risk | Tested |
|---|---|---|---|---|
| 1 | Moved date and user fields below stable rules (cache) | ~<n> at cache rate | none | n/a |
| 2 | Removed filler and duplicate rules | <n> | low | check |

## Optional, riskier cuts (not applied)
- <cut>: <saving>, <risk>

## Needs real data
- <what only usage logs or the user's key can settle>

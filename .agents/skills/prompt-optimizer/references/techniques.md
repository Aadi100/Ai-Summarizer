# Techniques and evidence

Ordered by typical saving. "Measured" means a published experiment reported the number; results vary by task and model, so test on your own inputs.

| Technique | What it saves | Evidence | Risk |
|---|---|---|---|
| Prompt caching with stable prefix | Input cost of the repeated part, every call | Provider docs. Anthropic: cache reads 0.1x input (0.05x on Claude Opus 5.5 / Sonnet 5.5), writes 1.25x (5 min) or 2x (1 h), 512-token minimum on current models. OpenAI: automatic, 1,024-token minimum, cached input up to 90-95% cheaper. Gemini 2.5: implicit caching, 75% discount, 1,024/2,048-token minimum. | None for quality. Any change early in the prompt breaks the cache after it. |
| Specify output length and format | Output tokens (often 4-5x the price of input) | Price lists, e.g. Claude Opus 5.5 $4 in / $20 out per 1M tokens | Too tight a limit can drop needed detail; test. Don't use max_tokens to shorten: it truncates. |
| Short or hidden reasoning | Output tokens | Measured: Chain of Draft (arXiv 2502.18600) used as little as 7.6% of chain-of-thought tokens with matching or better accuracy on its benchmarks (best case). | Hard multi-step tasks may need more reasoning; use the model's reasoning/effort setting and test. |
| Remove filler, repetition, hedges | 5-30% of input on hand-written prompts | promptslim measurements on sample prompts (estimates) | Low, if constraints are preserved (run the check). |
| Learned compression (LLMLingua family) | 2-20x input on long contexts | Measured: LLMLingua (arXiv 2310.05736) up to 20x with small loss on GSM8K but 8-13 point drops on BBH at 5-7x. LLMLingua-2 (arXiv 2403.12968): 2-5x, 1.6-2.9x faster end to end. | Output is hard to read; bigger losses on reasoning tasks. Best for long retrieved context, not instructions. |
| Fewer few-shot examples | Input | Common practice; test the cut | Format drift if the kept examples don't cover the cases. |
| Shorter input generally | Input, and often quality | Measured: "Same Task, More Tokens" (ACL 2024) found reasoning accuracy falls as input grows, well below the context limit. | Removing needed context hurts. |
| Key info at start or end | Quality at same tokens | Measured: "Lost in the Middle" (TACL 2024): best when relevant info is at the start or end. | None. |
| Reasoning before answer in JSON | Quality at same tokens | Measured: "Let Me Speak Freely?" (arXiv 2408.02442): strict JSON hurt reasoning (GPT-3.5 GSM8K ~77% -> ~49%), mostly from answer-before-reasoning; JSON helped classification. | None if you keep reasoning first or use built-in reasoning. |
| Route easy tasks to a smaller model | Cost per call | Measured: RouteLLM (arXiv 2406.18665) reported over 2x cost cuts in some settings. | Quality drop on hard inputs; route only after an A/B test. |
| Summarize old conversation turns | Input on long chats | Provider compaction features; common practice | Lost details; keep decisions and open items. |

## Sources

- LLMLingua: https://arxiv.org/abs/2310.05736
- LLMLingua-2: https://arxiv.org/abs/2403.12968
- Chain of Draft: https://arxiv.org/abs/2502.18600
- RouteLLM: https://arxiv.org/abs/2406.18665
- Same Task, More Tokens: https://aclanthology.org/2024.acl-long.818
- Lost in the Middle: https://arxiv.org/abs/2307.03172
- Let Me Speak Freely?: https://arxiv.org/abs/2408.02442
- Anthropic prompt caching: https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- OpenAI prompt caching: https://developers.openai.com/api/docs/guides/prompt-caching
- Gemini implicit caching: https://developers.googleblog.com/en/gemini-2-5-models-now-support-implicit-caching/

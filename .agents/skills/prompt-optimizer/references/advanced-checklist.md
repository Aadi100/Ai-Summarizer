# Advanced audit checklist

Work through each item. Record: finding, evidence (line), estimated tokens saved per call, fix.

1. **Size.** Count tokens of system prompt, tools, examples, documents, user turn. Which part is biggest?
2. **Cache breakers.** Anything that changes per call (date, time, ids, user name, `{placeholders}`, retrieved docs) above stable text? Move it below. Is caching on? Prompt over the provider minimum (Anthropic 512 on current models, OpenAI 1,024, Gemini 1,024-2,048)?
3. **Tool and schema bloat.** Tool descriptions repeated in prose? Unused tools sent every call? Huge schemas?
4. **Output.** Length and format stated? Example of the shape? Does it ask for preambles, restating the question, or summaries nobody reads?
5. **Reasoning.** Visible step-by-step requested but not needed? Is a reasoning/effort setting available instead?
6. **JSON order.** If JSON output with reasoning: reasoning field before the answer?
7. **Duplicates.** Same rule stated 2+ times, in different words?
8. **Examples.** More than 3? Near-identical ones?
9. **Role and tone.** Persona paragraph? ALL CAPS shouting?
10. **Documents.** Large reference text every call? Could it be retrieved per need, summarized, or cached?
11. **Placement.** In long prompts: documents first, question/task last.
12. **Conversation.** Long histories resent each turn? Old tool output kept forever? Summarize or trim.
13. **Model.** Is the task simple and checkable (classify, extract, format)? Candidate for a smaller model or lower effort, after an A/B test.
14. **Volume math.** tokens saved per call x calls per day x price per token = daily saving. Cached tokens count at the cache rate.

Rank fixes by saving x safety. Ship the safe ones (caching layout, filler, duplicates) first; A/B test anything that changes meaning, examples or model.

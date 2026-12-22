# Model pricing for coding workflows

Standard API prices in **USD per million tokens**, checked on 2026-12-21. These are not Claude or Codex subscription quotas. The tables compare models for planning, implementation, review and release work; they do not configure routing.

## Quick comparison

For requests with up to 100,000 input tokens, Haiku 5.5 and GPT-6 Luna have identical rates. At the same token counts, Terra costs 10× as much for uncached input and output, but only 5× as much for cache reads.

| Model | Uncached input | Cache read | Output |
| --- | ---: | ---: | ---: |
| Claude Haiku 5.5 | 0.10 | 0.01 | 0.50 |
| GPT-6 Luna | 0.10 | 0.01 | 0.50 |
| GPT-6.1 Terra | 1.00 | 0.05 | 5.00 |
| Claude Sonnet 5.5 | 2.00 | 0.10 | 10.00 |
| GPT-6.2 Sol | 2.00 | 0.10 | 10.00 |
| Claude Opus 5.5 | 4.00 | 0.20 | 20.00 |
| Claude Fable 5.2 | 8.00 | 0.20 | 40.00 |
| GPT-6.3 Astra | 8.00 | 0.40 | 40.00 |

## Long requests

Use the following rates for the **whole request** once its input exceeds the listed threshold, not just for the excess tokens. OpenAI counts cached input toward the threshold. Models not listed here keep the rates above within their supported context windows.

| Model | Input tokens | Uncached input | Cache read | Output |
| --- | ---: | ---: | ---: | ---: |
| Claude Haiku 5.5 | > 100,000 | 0.50 | 0.05 | 2.50 |
| GPT-6 Luna | > 272,000 | 0.20 | 0.02 | 0.75 |
| GPT-6.1 Terra | > 272,000 | 2.00 | 0.10 | 7.50 |
| GPT-6.2 Sol | > 272,000 | 4.00 | 0.20 | 15.00 |
| GPT-6.3 Astra | > 272,000 | 16.00 | 0.80 | 60.00 |

Cache writes are separate from reads and depend on retention time. For current rates, cache writes and nonstandard service tiers, see [Anthropic pricing](https://claude.com/pricing) and [OpenAI API pricing](https://developers.openai.com/api/docs/pricing). For included usage, see [Codex plan limits](https://developers.openai.com/codex/pricing).

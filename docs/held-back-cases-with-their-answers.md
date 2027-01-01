# The held-back cases, with their answers

**Don't read this while you work on the bot's prompts.** These 12 bugs are for the last run only, and knowing them would spoil it. [How the test set was built](how-the-review-test-set-was-built.md) has the sources and severities.

## Real bugs

| Case | What breaks |
|---|---|
| `dep-doctor-edit-check` | Edits of several lines are refused in files with Windows line ends |
| `dep-doctor-pin-edits` | A version number is replaced in the wrong place too |
| `dep-doctor-repeated-calls` | A call stays refused after the owner said yes |
| `dep-doctor-test-gate` | A missing file lets the agent finish untested |
| `label-rag-citations` | Right answers are refused for the form of a citation |
| `label-rag-index-build` | One slow request ends the whole index build |
| `sales-rag-agent-loop` | A failing query ends the question instead of going back to the model |
| `sales-rag-value-lookup` | "lowest" is taken for the region "West" |
| `script-scan-guard` | A harmless `grep` is stopped as a write |

## Planted critical bugs

| Case | What breaks |
|---|---|
| `credit-news-analyst-switches` | Visitors reach the paid model without the access code |
| `credit-news-hosted-dashboard` | One empty story blocks the server for good |
| `drug-rag-tracing` | Indexing one label deletes all the others |

`drug-rag-tracing` counts as data loss although the index can be built again, because that costs time and money. Somebody else might call it a wrong result, which would make it high.

# changeflow: multi-agent review of engineering change requests

![review flow](assets/review_flow.gif)

Every automotive supplier has an engineering change board. Someone writes "we want to change the coating on the housing bolts" or "the power module goes end of life, here's the replacement", and before anything happens, people have to work out which parts are affected, which internal rules apply, what can go wrong (safety, EMC, materials, homologation, supply), which tests and approvals are needed, and how long it all takes. It's slow, it depends on who happens to be in the room, and the paperwork is the same every time.

I built a workflow where five specialised agents prepare that package and a person makes the call:

1. a **requirements agent** pulls the parts, the type of change, the cost and the actual asks out of the free-text request
2. a **research agent** searches the engineering guidelines and the parts database through MCP tools
3. a **risk agent** classifies the change and lists the technical and regulatory risks, each with its source
4. a **planning agent** picks the work packages from a task catalog and works out the critical path
5. a **reporting agent** writes the decision document: recommendation, approvals, conditions, open questions, citations
6. a **human reviewer** signs off whatever the rules say is sensitive (safety-relevant parts, anything above 100,000 EUR, restricted substances), or asks for changes, or sends it back

It runs on LangGraph with an MCP tool server, retries, timeouts and fallbacks on every step, a human-in-the-loop gate that survives restarts, per-step traces and cost, and an automated evaluation against 24 labelled change requests.

The company in the examples, "Kestrel Drive Systems", is made up. It builds electric drive units for trucks and vans, and its guidelines, parts and change requests are all written by me (see [Data](#data-and-licensing)).

**Author:** Souad Essemyhij, MSc Robotics and Autonomous Systems, Universität zu Lübeck · [LinkedIn](https://www.linkedin.com/in/souad-essemyhi-742a9520b/)

---

## Contents

- [The problem](#the-problem)
- [Architecture](#architecture)
- [Data and licensing](#data-and-licensing)
- [Install and run](#install-and-run)
- [How it works](#how-it-works)
- [Evaluation metrics](#evaluation-metrics)
- [Results](#results)
- [Screenshots](#screenshots)
- [Limitations and failure cases](#limitations-and-failure-cases)
- [What I'd do next](#what-id-do-next)

## The problem

A change request touches a lot of rules at once. Take "raise the inverter switching frequency from 10 to 16 kHz to get rid of motor whine":

- The firmware runs on an ASIL D controller, so it's a Class A change. That means a safety impact analysis and an independent confirmation review.
- Switching frequency is an EMC topic, so EMC has to be re-tested, and EMC behaviour is part of the vehicle's type approval.
- Higher switching frequency means higher losses, so thermal margins need checking.
- And 16 kHz is outside the validated 8-12 kHz range, so the honest recommendation is: don't.

Missing any of these is expensive. Missing the human review on a safety-relevant change is the worst case. So the workflow is built around three things:

- **Every claim has a source.** Risks and conditions cite guideline sections (`emc-and-electrical#Switching frequency`), and the evaluation checks that the cited sections exist.
- **Sensitive changes always reach a person.** The gate re-checks the review rules in code after the risk agent has run, so a model that "forgets" to flag a Class A change can't skip the review. The evaluation's most important number is *missed reviews*, and CI fails if it isn't zero.
- **It keeps working when parts of it don't.** Tools time out, the LLM API returns 529, a model writes invalid JSON. Each step has retries and an ordered list of fallbacks, and every attempt is traced.

## Architecture

```mermaid
flowchart LR
    U[engineer / API client] -->|change request| API[FastAPI<br/>REST + review pages]
    API --> G
    subgraph G[LangGraph state machine]
        direction LR
        RQ[requirements] --> RS[research] --> RK[risk] --> PL[planning] --> RP[reporting] --> GT{gate}
        GT -->|sensitive| HR[[human review<br/>interrupt]]
        GT -->|not sensitive| FN[finalize]
        HR -->|approve / reject| FN
        HR -->|request changes| RP
    end
    subgraph S[each agent step]
        direction TB
        A1[Claude Sonnet] -.fails.-> A2[Claude Haiku] -.fails.-> A3[rules via MCP] -.fails.-> A4[rules, local data]
    end
    G <-->|MCP tool calls| M[MCP server<br/>search_guidelines · get_section<br/>get_part · find_parts<br/>get_task_catalog · approval_authority]
    M --- K[(guidelines · parts DB<br/>task catalog)]
    G <-->|checkpoints| PG[(PostgreSQL<br/>checkpoints · runs<br/>spans · reviews)]
    API --> PG
    G -. optional .-> LF[Langfuse]
    HR <-->|sign off| P[reviewer]
```

| Piece | Where |
|---|---|
| Graph, gate, human-review interrupt | `src/changeflow/graph.py` |
| Agents: Claude and rule-based | `src/changeflow/agents/claude.py`, `agents/rules.py`, prompts in `configs/prompts/` |
| MCP server and client | `src/changeflow/mcp_server.py`, `src/changeflow/tools.py` |
| Retries, timeouts, fallbacks, fault injection | `src/changeflow/resilience.py`, `src/changeflow/faults.py` |
| Traces, cost, Langfuse export | `src/changeflow/tracing.py`, `src/changeflow/llm.py`, prices in `configs/pricing.yaml` |
| Runs, spans, reviews, checkpointer | `src/changeflow/store.py` (PostgreSQL or SQLite) |
| API and review pages | `src/changeflow/api/` |
| Evaluation | `src/changeflow/evaluation.py`, thresholds in `configs/eval_thresholds.yaml` |

## Data and licensing

All data is invented for this project, with no real company, supplier or customer data. Details in [`data/README.md`](data/README.md).

- **Guidelines:** 10 documents, 40 sections: change process and classes, functional safety (ASIL ratings, confirmation reviews), materials (REACH/ELV, PFAS, IMDS), EMC and high voltage, thermal and mechanical, validation and testing, suppliers, software and cybersecurity, cost approval limits, homologation. Real standards (ISO 26262, UNECE R10/R155/R156, REACH, ELV, PPAP) are referenced the way a supplier's internal rules would, simplified and in my own words. **This is not regulatory guidance.**
- **Parts database:** 20 e-axle parts with ASIL rating, material, supplier, single-source flag, cost and volume.
- **Task catalog:** 23 work packages with owner, duration, prerequisites and the guideline section that requires each one.
- **Evaluation set:** 24 change requests written the way engineers write them, with gold labels for parts, change types, cost, guideline sections, risk categories, change class, human review, tasks, approvals and decision. The set has 11 Class A, 11 Class B and 2 Class C requests; 14 need a human review; 3 should be rejected; 1 is too vague to assess.

Licences: code MIT, data CC BY 4.0. Libraries: LangGraph (MIT), MCP Python SDK (MIT), FastAPI (MIT), WordLlama (MIT), Langfuse SDK (MIT).

## Install and run

Python 3.11+.

```bash
git clone https://github.com/souadessemyhij1999/engineering-change-agents.git
cd engineering-change-agents
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install --no-deps -e .
```

### Offline (no API key)

```bash
uvicorn changeflow.api.app:app                 # review UI on http://localhost:8000, API docs at /docs
bash scripts/run_offline_eval.sh               # evaluation + fault-injection experiments, about 3 minutes
python scripts/make_figures.py
pytest                                         # 35 tests, including the Claude code paths with a fake model
```

From the command line:

```bash
changeflow submit "Second source for DC-link capacitor" \
  "Purchasing asks for a second source for KD-4010 from Elkomp, who is not on our approved supplier list yet. Qualification budget about 35,000 EUR."
changeflow review <run_id> approve --reviewer souad      # or reject / request_changes --comment "..."
changeflow show <run_id>
```

### Docker (PostgreSQL, MCP server over HTTP, API)

```bash
docker compose up -d --build
```

The review UI is on http://localhost:8000. The MCP server runs as its own service on http://localhost:8001/mcp, so any MCP client can use the same tools.

### With Claude

The agents use Claude when `CHANGEFLOW_MODE=llm` and an Anthropic key is available. **Keep the key out of the repo and out of notebook cells.** There are three ways to run it:

- **Colab:** open `notebooks/02_colab_claude_agents.ipynb`, add the key under *Secrets* as `ANTHROPIC_API_KEY`, then run all cells. It compares Claude with the rule-based baseline on the same 24 requests.
- **GitHub Actions:** add the repository secret `ANTHROPIC_API_KEY` and start the `llm-eval` workflow by hand.
- **Locally:** run `export ANTHROPIC_API_KEY=...`, then `changeflow eval --mode llm --out reports/eval_llm.json`, or start the API with `CHANGEFLOW_MODE=llm`.

The default models are `claude-sonnet-5-5` (primary) and `claude-haiku-5-5` (fallback). Change them with `CHANGEFLOW_PRIMARY_MODEL` and `CHANGEFLOW_FALLBACK_MODEL`. Responses are cached on disk. The prices in `configs/pricing.yaml` are **placeholders** that only scale the cost numbers; check the current price list before comparing costs.

Optional tracing to Langfuse: set `CHANGEFLOW_LANGFUSE_ENABLED=true` plus `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST`. Each finished run is then also sent as a trace, with one observation per node, tool call and LLM call.

## How it works

**State machine.** The graph has five agent nodes, a gate, a human-review node, and finalize/failed end nodes. Each agent's output is a pydantic model (`ChangeRequest`, `Research`, `RiskAssessment`, `Plan`, `Report`) stored in the graph state. If a step fails on every strategy, the run goes to `failed` with the error instead of crashing.

**Human in the loop.** The gate checks the review rules from `change-process#Human review`: Class A, cost above 100,000 EUR, or a restricted substance or PFAS. It checks them again in code, on top of whatever the risk agent said. If a review is needed, the human-review node calls LangGraph's `interrupt()`, and the run's state sits in the checkpointer (PostgreSQL or SQLite) until someone answers through the API or the review page. Even a server restart in between is fine. The reviewer can:

- **sign off**: the run finishes as approved
- **send it back**: the run finishes as rejected
- **ask for changes**: the reporting agent runs again with the comment, and the graph pauses again (up to two rounds)

**MCP tools.** The agents get their knowledge through six MCP tools:

- `search_guidelines`: hybrid search, BM25 plus WordLlama embeddings with reciprocal rank fusion
- `get_section`
- `get_part`
- `find_parts`
- `get_task_catalog`
- `approval_authority`

The client keeps one MCP session open on a background event loop, so the synchronous graph nodes can call it with a timeout. By default the server runs in the same process; in Docker it's a separate service over streamable HTTP. The Claude research agent runs a real tool-use loop over these tools: Claude decides what to search and what to read in full. Section ids the model invents are dropped.

**Retries, timeouts, fallbacks.** Each agent step has an ordered list of strategies:

1. Claude Sonnet
2. Claude Haiku
3. the rule-based agent through MCP
4. the rule-based agent reading the knowledge base directly, for when the MCP server itself is down

Each strategy gets up to three attempts with exponential backoff on transient errors, and each attempt has a timeout. Transient errors are:

- timeouts
- rate limits, 529s and 5xx responses
- dropped connections
- invalid JSON or schema violations; on these the model gets one chance to fix its own output first

A non-transient error goes straight to the next strategy. Tool calls have their own timeout.

**Rule-based agents.** These implement the guideline text directly with keyword triggers and the parts database. They make the whole system run and get tested offline. They are also the last fallback when Claude is unavailable.

**Tracing and cost.** Every node, attempt, tool call and LLM call is recorded as a span with duration, status, error, tokens and cost. Spans are kept in the graph state, so they survive the review pause, and are written to the `spans` table. The run page shows them per agent, and `/api/metrics` sums them.

**Fault injection.** `FaultPlan` makes a chosen share of tool calls fail or hang, and agent steps or LLM calls fail, deterministically from a seed. The reliability experiment runs the whole evaluation with and without the retry/fallback layer.

## Evaluation metrics

`changeflow eval` runs all 24 change requests end to end, with an automatic reviewer that signs off whenever the gate stops, and scores each agent against the gold labels:

| Agent | Metrics |
|---|---|
| requirements | part F1, change-type F1, cost exact |
| research | recall of the guideline sections the expected tasks come from |
| risk | category precision, recall and F1; change class accuracy |
| gate | review recall and precision; **missed reviews** (must be 0) |
| planning | task precision and recall; plan validity (prerequisites first, no cycles) |
| reporting | decision accuracy, approvals F1, share of citations that point to real sections |
| end to end | completion rate, latency p50/p95, tokens, cost, tool calls, failed attempts, steps produced by a fallback |

`changeflow reliability` reruns the evaluation with injected failures, comparing a single attempt per step against retries plus fallbacks.

CI runs the offline evaluation on every push and fails the build if a metric drops below `configs/eval_thresholds.yaml`, or if any review is missed.

## Results

These results are for the **rule-based agents (offline)** on the 24 labelled change requests; full output is in `reports/eval_offline.json`.

![agent quality](assets/fig_agent_quality.png)

| Step | Metric | Score |
|---|---|---|
| requirements | parts F1 / change-type F1 / cost exact | 1.00 / 0.97 / 1.00 |
| research | evidence recall | 0.76 |
| risk | precision / recall / change class | 0.94 / 1.00 / 0.96 |
| gate | review recall / precision / missed reviews | 1.00 / 0.93 / **0** |
| planning | task precision / recall / valid plans | 0.92 / 0.99 / 1.00 |
| reporting | decision / approvals F1 / valid citations | 1.00 / 0.97 / 1.00 |
| end to end | completed / p50 latency / tool calls per run | 100 % / 18 ms / 8.75 |

Read this table with care. I wrote the guidelines, the labels and the rules, so it mostly shows that the three agree. It's a baseline, a regression check and a fallback, not evidence of intelligence. The interesting comparison is Claude against the same labels: run it in the Colab notebook or the `llm-eval` workflow. I haven't put Claude numbers here yet.

**Reliability.** The share of the 24 change requests that complete under injected failures (agent steps fail at half the tool-call rate):

![reliability](assets/fig_reliability.png)

| Tool-call failure rate | Single attempt | Retries + fallbacks | Failed attempts absorbed per run | Steps that needed a fallback per run |
|---|---|---|---|---|
| 0 % | 100 % | 100 % | 0 | 0 |
| 5 % | 29 % | 100 % | 1.0 | 0.08 |
| 10 % | 13 % | 100 % | 1.6 | 0.25 |
| 20 % | 17 % | 100 % | 2.7 | 0.50 |
| 30 % | 0 % | 100 % | 4.8 | 0.75 |

Two more results:

- **Hanging tools:** with 5 % of tool calls hanging for 5 s against a 1 s tool timeout, a single attempt finishes 58 % of runs. With retries all 24 finish, and median latency goes from about 20 ms to about 1.1 s.
- **MCP server down:** every step that uses tools switches to the local-data fallback and the run still finishes. That fallback is recorded as `rules:local-data` in the trace.

Decision accuracy and missed reviews didn't change under any of these faults, because the fallbacks produce the same output.

## Screenshots

| | |
|---|---|
| ![runs](assets/ui_runs.png) Change requests, status and recommendation | ![review](assets/ui_review_needed.png) A Class A change waiting for sign-off, with the decision document and per-agent trace |
| ![rejected](assets/ui_rejected_change.png) 16 kHz request: recommendation *reject*, reviewer agrees | ![revised](assets/ui_revised_after_comment.png) After "ask for changes": the report is regenerated with the comment and waits again |

## Limitations and failure cases

- **Keyword rules can't read negation.** ECR-11 asks for a halogen-free cable jacket and says "shielding and routing stay the same". The rule-based risk agent sees *shielding* on a harness and adds an EMC risk, an EMC re-test and a homologation review. That makes it a Class A change and triggers an unnecessary human review: the gate's one false positive. A false positive costs a reviewer five minutes; a false negative would be much worse, which is the direction I'd rather err in.
- **Single keywords cross topics.** On ECR-08 (gear machining moves to another plant) the word *gear* adds a mechanical risk. "Same process" also adds a *process* change type. The plan is still right, but the labels are noisy.
- **Research recall is the weakest number (0.76).** Fixed queries per change type miss sections like `homologation#Type approval relevance` when the request doesn't use those words. That's why some risks in the report show "-" as their source. The Claude research agent decides its own queries, which is where I'd expect the biggest improvement.
- **Circular evaluation.** As said above, the offline scores measure agreement between my labels and my rules. Labels from engineers who didn't write the rules would be the real test.
- **Plans are sequential estimates.** Durations come from the catalog. There's no resource levelling, calendar, or parallel lab capacity, and the customer-notification lead time (12 weeks) dominates most critical paths.
- **The reviewer approves the document, not each claim.** There's no per-risk accept/reject yet. A reviewer who disagrees with one risk has to ask for changes in free text.
- **Pricing is placeholder data**, and costs are computed from token counts, not invoices.
- **One worker per process.** Runs execute in background threads of the API process. For real load, the graph should run in a worker queue, and LangGraph's checkpointer already makes that possible.

## What I'd do next

1. Run the Claude agents on the evaluation set and put both results side by side here, including the reliability experiment with real API errors.
2. Get change requests and labels from engineers who didn't write the rules, and measure agreement between two human labellers as a ceiling.
3. Let the reviewer accept or reject individual risks and tasks, and feed those decisions back as evaluation labels.
4. Move run execution into a worker queue, and stream node progress to the UI.
5. Add an LLM-as-judge check on the decision document (is every condition backed by the cited section?), calibrated against human labels.
6. Expose the workflow itself as an MCP tool, so a change request can be submitted from any MCP client.

## License

MIT for the code, CC BY 4.0 for the data. © 2026 Souad Essemyhij.

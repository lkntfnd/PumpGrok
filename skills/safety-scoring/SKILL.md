---
name: safety-scoring
description: Read and tune the scored safety report per token, apply the thresholds table, and mark blind checks blind instead of passing them.
bots:
  - bot-05-rug
gates:
  - G-2
required_tools:
  - safety.score_report
required_data:
  - solana_rpc
permissions:
  max_side_effect: read
  network: true
  filesystem: none
fixtures:
  - tests/fixtures/http/authority_ok.json
---

# Safety Scoring

## L1 - Summary

RUG scores every candidate with `safety.score_report` before it can proceed: authorities, holders, and liquidity each report pass, fail, or blind with reasons. Blind is not a pass; a blind check routes to RISK judgment, never to silent approval. RISK consumes the verdict through `risk.check_limits`, not by re-running the checks.

```
all checks pass -> scored report attaches to the ticket -> RISK rules
any check fails -> candidate blocked with reasons
any check blind -> marked blind, routed to RISK; never treated as pass
```

## L2 - Method

1. S1 - Run the report: call `safety.score_report` for the candidate mint. Read every per-check outcome plus its reason; the top-line score never overrides a failing check.
2. S2 - Apply the thresholds table: compare each component against the pinned thresholds (authority flags, top-holder concentration, liquidity floor multiple). Thresholds change only through a reviewed config change, not per-ticket judgment.
3. S3 - Handle blind honestly: when a check cannot run (missing data, degraded RPC), mark it blind with the cause and route the ticket to RISK. Blind plus urgency is still blind.
4. S4 - Attach the verdict: store the full report with the ticket so RISK, WHALE, and the journal all read the same reasons. Summaries without reasons are not verdicts.
5. S5 - Tune by evidence: threshold changes require replay evidence across the fixture sets showing fewer misses without new false safety. Tune the table, never the individual ticket.

## Dev forensics (SAFE-8 and bundler_cluster)

With `forensics.enabled`, the `deployer_history` and `bundler_cluster` rows come from a
creator-wallet scan instead of a signature count. Read them as follows:

| Row status | Forensics verdict | Meaning |
|---|---|---|
| fail | KILL | a hard kill fired; the whole report is KILL, not appealable |
| warn | LOW_TRUST | no hard kill, trust score below `forensics.pass_score` |
| pass | PASS | no hard kill, trust score at or above the pass line |
| blind | BLIND / unavailable | history capped, timeout or read error; route to RISK |

Hard kills (codes appear in the row reason):

- `PRIOR_DUMP`: on an earlier launch the dev sold >= 80% of a >= 2% stake within 30 minutes
- `SERIAL_LAUNCHER`: >= 3 launches in 30 days and >= 66% of them never graduated
- `RUGGER_LINK`: the dev, its funder or the funder's funder is in the flagged book
- `BUNDLED_LAUNCH`: dev plus linked early buyers hold >= 15% of supply
- `DEV_SELLING_NOW`: the dev already sold >= 50% of the current stake

Early buyers link to the dev when the dev funded them, or when a shared funder or the
dev's direct funder funded them within 24h of launch. Funders typed `exchange` (paid plan)
or `busy` (300+ transactions, a hot wallet or service) never link, transfers under 0.01 SOL
never count as funding (dust and address poisoning), and the funder's funder only feeds
`RUGGER_LINK`. The bundle check runs only when the scanned curve window holds the mint's
create transaction; otherwise the row is blind. The free plan cannot type exchanges, so the funder is reported as
an address, never guessed. Creators that dump are written to `forensics.flagged_path`;
funders are never auto-flagged. These rules lower the odds of a rug; they cannot rule
one out, because a careful creator rotates to a fresh wallet.

## Failure modes

| Symptom | Cause | Action |
|---|---|---|
| Blind treated as pass | Score-first reading of the report | Re-grade; blind always routes to RISK |
| Threshold edited per ticket | Pressure to clear a favorite | Revert; thresholds change only by reviewed config |
| Missing reasons | Truncated or summarized report | Re-run the full report; reasons are the verdict |
| Stale data scored as fresh | Degraded RPC behind the checks | Mark the affected checks blind with the data age |
| SAFE-8 blind on a busy creator | Creator history exceeds the scan cap | Treat as blind; a paid plan or a manual review can close it |

## References

- Tool: `safety.score_report` (scored report with per-check reasons)
- Fixture: `tests/fixtures/http/authority_ok.json` (recorded authority response shape)
- Gate G-2: scored verdicts feed approval-gated flow
- Companion skills: `risk-audit` (authority checklist), `holder-and-flow-analysis` (concentration detail)

# Matching rules, data quality and methodology

Values live in `config/rules.yaml`. Every run stores the whole rule set and its hash, and each FX match stores the rate ID and value used. Change `version` when you change a rule.

## Data quality (per row)
Required: transaction ID, type, amount, currency, time, account, status. Codes must be known for that feed. Amounts must be positive with at most two decimals (never silently rounded). Times must match the feed's format exactly. A failing row is rejected with every reason; a wrong header, bad encoding or unreadable CSV fails the whole file. Nothing is dropped.

## Order of evaluation
1. **Duplicates.** Records from one source with identical business content: one is kept, the rest are `DUPLICATE_SUSPECTED`.
2. **Reference groups** (channel + reference with punctuation and case removed).
   - More than one record on a side: `REFERENCE_CONFLICT`.
   - A counterpart already consumed by another match: `REFERENCE_CONFLICT`.
   - One each: type and direction, status, currency (or an FX rule), amount (exact), and time window (900 s) must all pass. A reference alone never reconciles.
3. **Fuzzy.** Candidates must have the same channel, currency, type, direction and **exact amount**, within 1800 s.
   `score = 0.40 × reference similarity + 0.35 × same account + 0.25 × (1 − seconds apart / 1800)`
   Automatic only if score ≥ 0.85, same account, reference similarity ≥ 0.80, and each record is the other's best candidate by at least 0.10. Otherwise, score ≥ 0.55 goes to `MANUAL_REVIEW` (connected candidates share one case); below that is rejected.
4. **Left over:** `PENDING_COUNTERPART` (`REVERSAL_PENDING` for reversals and refunds). Severity is LOW within `lateness_days` of the business date and HIGH after it. It is never declared lost.

`FAILED` records with no successful counterpart are `NOT_ELIGIBLE`. `PENDING` records go to review.

## Multi-currency
Currencies are compared only through a listed `fx` rule, and only when the references already match. The rate is the latest one effective at the channel transaction time; missing, stale (> 24 h) or conflicting rates go to review. `expected = round(amount × rate)` with half-even rounding; the ledger difference must be within tolerance and is stored separately from principal. Fees are never netted into transaction amounts.

## Settlement (many-to-one)
Per settlement batch: gross = signed successful channel transactions (refunds and reversals negative, duplicates excluded); fee = sum of per-transaction rounded fees; net = gross − fee. The statement must agree on currency, gross, fee, net and count, then ledger postings must sum to net. A shortfall is `PARTIALLY_SETTLED` only where the channel rule allows it.

## Evaluation
The generator labels every economic event. `evaluate` reports precision, recall, false matches (wrong counterpart, and pairs that should have needed review, separately), missed matches by label, outcomes by label and settlement disagreements.

**Known weakness:** if a counterpart is missing and another record has the same amount and account, close in time, with a nearly identical (for example sequential) reference, the fuzzy rule treats it as a typo and matches it. `test_known_limit_sequential_reference_single_candidate` pins this down. With sequential real-world references, raise `min_auto_reference_similarity` above 1.0 to disable automatic fuzzy matching. A late true counterpart to an already-matched reference is raised as `REFERENCE_CONFLICT` for an operator to unmatch.

# Sentinel failure case

## Paraphrased evidence was rejected

The first evidence-agent contract allowed the model to write a natural-language summary of a transaction. That creates a subtle risk: a model can turn an exact amount into a rounded amount or infer a merchant fact while still sounding plausible.

The recovery is now explicit. `transaction_facts` and `timeline` entries must point to a source field and copy its value exactly. The grounding validator rejects absent fields, mismatched values, omitted citations, and packets that do not require human approval. The agent retries once; after two invalid responses, the deterministic fallback copies the source JSON directly. The fallback path is covered by `backend/tests/test_evidence_agent.py`.

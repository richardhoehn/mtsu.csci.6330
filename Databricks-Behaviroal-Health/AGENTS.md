# Databricks project instructions

- Keep the ingestion, transformation, and Delta publication runnable in one Python notebook on Databricks Free Edition serverless compute.
- Use the cited public SAMHSA ZIPs and exact archive members. Support both HTTPS and original ZIPs staged in the Unity Catalog volume.
- Preserve the cohort definition and item-specific yes/no denominators. Keep skipped or missing responses distinct from a no answer.
- Validate archive inputs and the 51 state or D.C. matches before publishing the project Delta table.
- Update the README and architecture diagram when the data source or ingestion steps change. Keep the partition timing results as historical reference.

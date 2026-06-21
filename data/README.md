# Dataset

The system needs a dataset of search queries with a **count** (search frequency)
per query, ≥ 100,000 rows. CSV format:

```csv
query,count
iphone,100000
iphone 15,85000
iphone charger,60000
java tutorial,40000
```

## Default: synthetic dataset (120,000 rows)

`generate_dataset.py` builds a realistic, self-contained dataset:

- A vocabulary of brands, products, attributes, modifiers and tutorial terms is
  combined into ~120k distinct queries with a realistic **prefix distribution**
  (many queries share prefixes like `iphone…`, `macbook…`, `samsung…`).
- Counts follow a **Zipf-like law** (`count ≈ C / rank^0.85` with noise): a few
  head queries are very popular, a long tail is rare — mirroring real search
  traffic, which is what stresses a typeahead system.
- Fixed random seed (42) → reproducible.

Regenerate:

```bash
python data/generate_dataset.py        # writes data/queries.csv
python -m backend.ingest --force       # reload into SQLite
```

## Using a real open-source dataset instead

Any dataset with text entries + a count works. Good options:

| Dataset | Notes |
|---|---|
| **AOL search query logs** | Real search queries; aggregate by query to get counts. |
| **Wikipedia page titles** (`page` dump / pageview counts) | Titles as queries, pageviews as counts. |
| **Amazon product titles / catalogs** | Product names; derive counts from review counts or sales rank. |
| **Google Trends / Kaggle search datasets** | Often already aggregated with volume. |

To use one:

1. Produce a CSV with the header `query,count`. If your source has no counts,
   aggregate: `count = number of occurrences of that query`.
2. Save it as `data/queries.csv` (or point `DATASET_CSV` at it).
3. Reload: `python -m backend.ingest --force`.

The loader lowercases and trims queries and skips rows with missing/invalid
counts.

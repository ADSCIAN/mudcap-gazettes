# mudcap-gazettes

Natural-disaster recognition acts from two official gazettes, as tables keyed to
the Eurostat LAU and NUTS geography:

- **France**: the interministerial *arrêtés* recognizing a commune in a state of
  natural disaster (*catastrophe naturelle*, CatNat, loi 82-600 of 13 July 1982),
  from the *Journal officiel*, joined to the GASPAR register of the ministry;
- **Belgium**: the acts recognizing a *calamité* (public, natural public or
  agricultural calamity), federal royal decrees from 1978 and regional acts since
  the regionalization of the Calamity Fund, from the *Moniteur belge / Belgisch
  Staatsblad*.

Every hazard is kept (floods, drought, storms, ground movements, earthquakes and
the rest), so the tables are a complete record of what each gazette recognized.
Each act keeps its verbatim title, hazard wording and place names next to the
codes derived from them, so every derived value can be checked against the act.

The package was developed by ADSCIAN for the MUDCAP project (Interreg
North-West Europe), where the acts serve as official evidence of flood and
mudflow events in the PMF Database.

## Outputs

`mudcap-gazettes` writes, under `data/`:

| File | One row per |
|---|---|
| `fr/journal_officiel_catnat.csv` | French decree, with its full text |
| `fr/journal_officiel_catnat_communes.csv` | French decree × commune, recognized or refused |
| `be/moniteur_belge_calamites.csv` | Belgian act, with its full text |
| `be/moniteur_belge_calamites_lau.csv` | Belgian act × place |
| `combined/acts.csv` / `.parquet` | act, both countries |
| `combined/act_municipalities.csv` / `.parquet` | act × place, both countries |

The country tables keep every source-specific column. The two combined tables
keep the columns both countries fill with the same meaning:

**`acts`**: `country`, `act_id` (NOR or numac), `authority`, `title`, `link`,
`act_category` (recognition, amendment, extension, procedural, translation),
`regime` (catastrophe naturelle, or the Belgian calamity type), `hazard_terms`
(verbatim), `hazard_type` (standardized), `event_start`, `event_end`,
`event_date_precision`, `signature_date`, `publication_date`, `location_scope`,
`n_lau_recognised`, `n_lau_refused`, `text_source`.

**`act_municipalities`**: `country`, `act_id`, `status` (recognised, refused,
or mentioned for Belgian acts that amend or translate), `place` (verbatim),
`match_method`, `lau_id`, `lau_name`, `nuts3`, `nuts3_name`, `nuts2`,
`nuts2_name`, `nuts1`, `nuts1_name`, `hazard_code` (GASPAR code, France),
`hazard_label`, `hazard_type`, `event_start`, `event_end`,
`event_date_precision`, `motivation` (France, refused communes).

Key conventions:

- **Geography.** Both countries use GISCO LAU 2024 and NUTS 2024. For France
  the LAU is the INSEE commune code, and for Belgium the NIS code of the 581
  municipalities before the January 2025 mergers. `lau_id` is the GISCO id
  (`FR_01001`, `BE_21001`). A Belgian act naming a whole region or province has
  one row at that NUTS level, with no LAU.
- **`match_method`** says how a place name was tied to its code. For France it
  is `insee`, `name`, `name-national`, `dept` (NUTS only) or `unmatched`. For
  Belgium it is `municipality`, `sub-municipality`, `sub-municipality-context`,
  `merged-2025`, `alias`, `region`, `province`, `country`, `ambiguous` or
  `unmatched`.
- **`event_date_precision`** is `day` when the act states the days and
  `period` when it names only months or years ("de janvier à septembre 2002"),
  widened to their first and last day.
- **`hazard_type`** maps the source vocabulary to EM-DAT-style types. In France,
  GASPAR codes ICB (floods and/or mudflows), IRN (groundwater flooding) and COB
  (mudflow) are Flood. In Belgium, floods and every heavy-rain wording are Flood.
  To select flood and mudflow acts, filter on `hazard_type` containing `Flood`.

## Install and run

Python 3.12 or later, with [uv](https://docs.astral.sh/uv/):

```bash
uv sync --all-extras
```

French pipeline:

```bash
uv run mudcap-gazettes gisco                # LAU/NUTS reference tables
uv run mudcap-gazettes fr gaspar --refresh  # GASPAR register
uv run mudcap-gazettes fr dump              # latest Journal officiel bulk dump
uv run mudcap-gazettes fr jorf              # decrees from the bulk dump
uv run mudcap-gazettes fr update            # then the daily archives since
uv run mudcap-gazettes fr build
```

DILA regenerates the bulk dump (over 1.5 GB) a few times a year and lists only
the last few weeks of daily archives. To update, run `fr update` at least every
few weeks. After a gap longer than that, start again from `fr dump`.

Belgian pipeline and the combined tables:

```bash
uv run mudcap-gazettes be scrape            # search, fetch and read the acts
uv run mudcap-gazettes be build
uv run mudcap-gazettes combine
uv run mudcap-gazettes export               # data release folder and zip
```

Every request is cached under `.cache/`, so a rerun only fetches what is new.
Two optional steps of the Belgian pipeline call the Mistral API: OCR of the
acts published before 1997, which exist only as scans, and a fallback for act
scopes the rules cannot read. Both need `MISTRAL_API_KEY` in the environment or
in a `.env` file, are billed, and are cached; without a key the acts are flagged
(`pdf-pending-ocr`, `unparsed`) instead.

`export` writes the data release to `data/release/`. It holds the combined
tables, the country tables without their text, the act texts as a separate
corpus, a data README with the schema, sources and licence, and a checksum per
file.

`notebooks/overview.ipynb` describes the combined tables: coverage over time,
hazards, and maps of recognitions per municipality.

## How the tables are built

**France.** GASPAR is the reference for which communes each decree recognized,
under which hazard and for which dates. The decree's annex, read from the
Journal officiel XML, adds the refused communes and their motivations. Annexes
come in three layouts (HTML tables since about 2022, prose lists grouped by
department and hazard before that, and old one-paragraph texts), and each is
parsed with rules that keep the names verbatim. GASPAR and annex lists are
compared for every decree, and disagreements are reported, never hidden. Names
are matched to GISCO on the INSEE code, else on the name within the department.

**Belgium.** The gazette search is queried for "calamité" in the titles of
royal decrees and regional decrees. Hazards, regime, act category and event
dates are read from the title. The scope is read from the enacting articles by
rule-based frames that return slices of the act, so place names are verbatim.
Names are then resolved to LAU 2024 through Statbel municipality and
sub-municipality names (OpenDataSoft), curated aliases, and the 2025 merger
table.

## Known limitations

- **48 Belgian acts from before 1997 exist only as scans.** Their text comes
  from Mistral OCR (`text_source = pdf-ocr`). Misread names are mapped to
  their municipality by aliases, but only when the list heading they sit under
  settles them. Without an API key, these acts are flagged `pdf-pending-ocr`
  and have no place names.
- **French decrees from 1982 to 1993** are often in the Journal officiel dump by
  title only (`text_source = title-only`). Their recognized communes come from
  GASPAR when it holds the decree. GASPAR identifies some of these decrees only
  by their signature date. When several decrees share that date, the match is
  left open, so a decree can appear once from GASPAR and once from the dump.
- **Refused communes are complete in France only.** Belgian acts rarely list
  refusals, and the few that do are not read.
- **Some agricultural acts list crops**, which the Belgian scope reader can keep
  as place names. They stay in the table as `unmatched`, as do hamlets and
  Brussels quarters.
- **Communes merged or abolished since a French decree** that GISCO no longer
  knows keep their NUTS code but no LAU.

## Citation

Cite the software as given in `CITATION.cff`. When the tables are released,
they carry this title:

> Natural-disaster recognition acts in France and Belgium, 1978–2026: CatNat
> decrees from the Journal officiel and the GASPAR register, and calamity acts
> from the Moniteur belge / Belgisch Staatsblad, linked to Eurostat LAU and
> NUTS 2024.

Please also acknowledge the sources below, as their licences require.

## Sources and licences

| Source | Licence |
|---|---|
| Journal officiel (DILA open data, JORF) | Licence Ouverte / Etalab 2.0 |
| GASPAR, base nationale (data.gouv.fr) | Licence Ouverte / Etalab 2.0 |
| Moniteur belge / Belgisch Staatsblad | Official acts, not protected by copyright (Code de droit économique, art. XI.172 §2) |
| Eurostat GISCO LAU and NUTS | © European Union; administrative boundaries © EuroGeographics |
| Statbel administrative units via OpenDataSoft | used for name lookup, cached, not redistributed |

The code is released under the MIT licence (`LICENSE`). The derived tables are
intended for release under CC BY 4.0, with the source attributions above. They
are not stored in this repository. Boundary geometries are downloaded at run
time and never redistributed.

## Development

```bash
uv run pytest
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
```

Run `mudcap-gazettes` from the repository root, or set
`MUDCAP_GAZETTES_CACHE` and `MUDCAP_GAZETTES_DATA` to move the cache and the
outputs. Each pipeline step prints a drift report: titles without a known
hazard, scopes it could not read, names it could not resolve. A new drafting
style shows up there first.

This repository replaces `ADSCIAN/mudcap-journal-officiel` and
`ADSCIAN/mudcap-moniteur-belge`.

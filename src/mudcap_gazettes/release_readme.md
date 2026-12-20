# Natural-disaster recognition acts in France and Belgium, 1978–2026

CatNat decrees from the Journal officiel and the GASPAR register, and calamity
acts from the Moniteur belge / Belgisch Staatsblad, linked to Eurostat LAU and
NUTS 2024.

Version $version, built on $date by mudcap-gazettes $version
(https://github.com/ADSCIAN/mudcap-gazettes, tag v$version).

Authors: Damien Delforge (ADSCIAN), Alice Alonso, Bram Valkenborg.

## What this is

These are the acts by which France and Belgium officially recognize a natural
disaster, with each recognized municipality linked to the Eurostat LAU 2024 and
NUTS 2024 codes:

- **France:** the interministerial decrees recognizing communes in a state of
  natural disaster (*catastrophe naturelle*, loi 82-600 of 13 July 1982), with
  both recognized and refused communes;
- **Belgium:** the federal and regional acts recognizing a public, natural
  public or agricultural calamity.

Every hazard is kept, not only floods. Titles, hazard wordings and place names
are verbatim from the acts, next to the codes derived from them.

It was built for the MUDCAP project (Interreg North-West Europe), where the acts
serve as official evidence of flood events.

## Files

| File | Rows | One row per |
|---|---:|---|
| `combined/acts.csv` / `.parquet` | $n_acts | act, both countries |
| `combined/act_municipalities.csv` / `.parquet` | $n_places | act × place, both countries |
| `france/journal_officiel_catnat.csv` | $n_fr_acts | French decree, all source columns |
| `france/journal_officiel_catnat_communes.csv` | $n_fr_places | French decree × commune |
| `belgium/moniteur_belge_calamites.csv` | $n_be_acts | Belgian act, all source columns |
| `belgium/moniteur_belge_calamites_lau.csv` | $n_be_places | Belgian act × place |
| `corpus/act_texts.parquet` / `.jsonl.gz` | $n_texts | act with a text |

All files are UTF-8. The tables join on `act_id` (`nor` in the French tables,
`numac` in the Belgian ones). Empty cells mean "not stated" or "not resolved".

Most users need only the two `combined` tables. The country tables keep the
columns specific to each source. The full texts are in `corpus`, a separate file
to keep the tables light.

## Combined tables

**`acts`**:

- `country`, `act_id` (NOR or numac), `authority`, `title`, `link`;
- `act_category`: recognition, amendment, extension, procedural or translation;
- `regime`: catastrophe naturelle, or the Belgian calamity type;
- `hazard_terms` (verbatim) and `hazard_type` (EM-DAT-style);
- `event_start`, `event_end` and `event_date_precision`;
- `signature_date` and `publication_date`;
- `location_scope`;
- `n_lau_recognised` and `n_lau_refused`;
- `text_source`.

**`act_municipalities`**:

- `country`, `act_id`;
- `status`: recognised, refused, or mentioned for Belgian acts that amend or
  translate;
- `place` (verbatim) and `match_method`;
- `lau_id`, `lau_name`;
- `nuts3`, `nuts3_name`, `nuts2`, `nuts2_name`, `nuts1`, `nuts1_name`;
- `hazard_code` (GASPAR code, France), `hazard_label` and `hazard_type`;
- `event_start`, `event_end` and `event_date_precision`;
- `motivation` (France, refused communes).

**Conventions:**

- **LAU.** `lau_id` is the GISCO LAU 2024 identifier. In France it is the INSEE
  commune code (`FR_01001`). In Belgium it is the NIS code of the 581
  municipalities before the January 2025 mergers (`BE_21001`).
- **Areas.** A Belgian act naming a whole region or province has one row at
  that NUTS level, with no LAU.
- **`match_method`** says how each place name was tied to its code. It is
  never guessed: an unresolved name is `unmatched` or `ambiguous`.
- **`event_date_precision`.** `day` means the act states the days. `period`
  means it names only months or years, widened here to their first and last
  day.
- **Flood records.** Filter on `hazard_type` containing `Flood`. In France,
  that is the GASPAR codes ICB ("inondations et/ou coulées de boue"), IRN and
  COB. In Belgium, it is floods and every heavy-rain wording. The legal
  category ICB does not say whether mud occurred, so these acts cannot
  separate muddy floods from other floods.

## Corpus

`corpus/act_texts` gives each act's text with `country`, `act_id`, `title`,
`link`, `publication_date` and `text_source`. The text comes from one of three
places:

- **French decrees:** the Journal officiel XML, with articles and annex (`annex-table`,
  `annex-prose` or `unparsed`).
- **Belgian acts:** the act page (`html`) or, for the $n_ocr acts published
  before 1997 that exist only as scans, Mistral OCR (`pdf-ocr`).

Acts held only as a title, or known only from GASPAR, have no text and are not
in the corpus.

## Known limitations

- **French decrees from 1982 to 1993** are often held by title only. Their
  recognized communes then come from GASPAR. GASPAR identifies some of these
  decrees only by their signature date. When several decrees share that date,
  a decree can appear twice: once from GASPAR and once by title.
- **Refused communes are complete in France only.**
- **Unresolved names.** A few Belgian names stay unresolved: hamlets, Brussels
  quarters, crops and insects listed by agricultural acts, and page furniture
  from the scans.
- **Communes merged since a French decree** that GISCO no longer knows keep
  their NUTS code but have no LAU.

## Sources and licences

This dataset is released under the Creative Commons Attribution 4.0
International licence (CC BY 4.0). Please cite it, and acknowledge its sources:

| Source | Publisher | Licence |
|---|---|---|
| Journal officiel de la République française (JORF) | DILA | Licence Ouverte / Etalab 2.0 |
| GASPAR, arrêtés de catastrophe naturelle | Ministère de la Transition écologique (DGPR) | Licence Ouverte / Etalab 2.0 |
| Moniteur belge / Belgisch Staatsblad | SPF Justice | Official acts, not protected by copyright (CDE art. XI.172 §2) |
| LAU 2024 and NUTS 2024 codes and names | Eurostat, GISCO | © European Union, reuse with attribution |

No boundary geometry is included. To map the tables, join `lau_id` or the NUTS
codes to the GISCO boundaries (administrative boundaries © EuroGeographics).

`SHA256SUMS.txt` lists a checksum for every file.

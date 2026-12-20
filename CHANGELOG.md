# Changelog

## 1.0.0 (2026-12-20)

First release. It merges `ADSCIAN/mudcap-journal-officiel` and
`ADSCIAN/mudcap-moniteur-belge` (both at their 21 September 2026 state) into
one package with a single command line, one output schema and one geography.

### Structure

- **Package and command line:** one `mudcap_gazettes` package, with `fr`, `be`
  and `common` modules and the `mudcap-gazettes` command.
- **Ported pipelines:** both were ported first with unchanged behavior, and
  their outputs checked identical to the originals before any fix.
- **Combined tables:** new `acts` and `act_municipalities` tables, as CSV and
  Parquet.
- **Shared geography:** GISCO LAU 2024 and NUTS 2024 for both countries. In
  Belgium this is the 581 municipalities before the 2025 mergers.
- **Polite HTTP layer:** an honest client name, retries, and streamed, cached
  downloads.
- **New `fr dump` step:** finds and downloads the latest Journal officiel bulk
  dump, which used to be a manual download.
- **New `export` step:** assembles the data release, with the tables, the act
  texts as a corpus, a data README and checksums.
- **Engineering:** type hints checked by `mypy --strict`, NumPy docstrings,
  ruff, unit tests and CI.
- **Outputs and references out of git:** outputs and reference layers are no
  longer committed, and boundary geometries are downloaded at run time only.

### France

- **Amending decrees:** Article 1 prose ("en ce qui concerne la commune de X
  ... sont remplacées par ...") is no longer read as a list of communes.
- **Hazard on the heading:** a status heading that names the hazard ("Communes
  non reconnues ... au titre des mouvements de terrain ...") now passes it to
  its list. About 3,300 refused rows had no hazard before.
- **Wrapped hazard lines:** they are glued back together, so the dates on
  their second line are read.
- **Dates and codes for refused rows:** event dates are read from the hazard
  text of the prose annexes, and refused rows get a GASPAR hazard code. Before,
  about 36,000 rows had no date and 52,000 no code; now every row has both.
- **2019–2022 annex layout:** lists without the "Communes de" prefix are now
  read, which adds the refused communes of those decrees.
- **Commune lines:** "Commune du / des X" lines are read without mangling the
  name (before, "Communes des Essards" gave "s Essards").
- **Drought code:** "hors sécheresse géotechnique" is now coded MVT (ground
  movement), not SEC (drought).
- **COB ("coulée de boue")** is now filed as Flood, like ICB, not as Landslide.
- **Decrees known only to GASPAR** take their signature and publication dates
  from GASPAR, with category `recognition`.
- **Every decree is kept**, including decrees with no commune list. The ones
  held in the dump by title only are marked `title-only`.
- **Date precision:** a new `event_date_precision` column.
- **Removed fallback:** the documented but unimplemented Mistral fallback was
  dropped from the documentation.

### Belgium

- **Scope columns:** `location_scope`, `location_level` and `location_method`
  are now written. Before, they were computed but only printed.
- **Date precision:** a new `event_date_precision` column. `period` marks dates
  widened from a month or year that the act names.
- **New act × place table:** each place resolves to LAU 2024 by municipality or
  sub-municipality name, curated aliases, sub-municipality names settled by
  their neighbors, 2025 mergers, or regions and provinces at NUTS level.
- **Per-municipality table removed:** the old `calamites_by_lau.csv` is gone.
  Its area column held population density.
- **Scanned acts:** the 48 acts that exist only as scans are read by OCR.
  Province headings in their lists ("In de provincie Limburg") are no longer
  taken for places, and OCR slips and pre-1977 names have aliases, each checked
  against its list heading.
- **Federal extensions:** the "portant élargissement de l'étendue géographique"
  acts are now extensions, not procedural acts, so their communes count as
  recognized. "déterminant" titles are procedural.
- **LAU names:** they now use GISCO's national name ("Aalst"), not its Latin
  name, which in Flanders is the French exonym ("Alost").
- **Sections lists:** a list ending in ")." no longer leaves ")" on the last
  name.

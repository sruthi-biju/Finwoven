# Reference datasets: licence review (2026-12-09)

Purpose: decide which public datasets may shape the synthetic simulator's distributions
(handbook §7). Review requested by the owner on 2026-12-09. Checked against the official pages
listed; this is an engineering review, not legal advice.

| Dataset | What it is | Licence / terms found | Usable for Finwoven? |
|---|---|---|---|
| UCI Bank Marketing (Moro, Rita, Cortez 2014) | Anonymised records of a Portuguese bank's phone marketing campaigns | **CC BY 4.0** (stated on the UCI page). Attribution: Moro, S., Rita, P., & Cortez, P. (2014). Bank Marketing [Dataset]. UCI ML Repository. https://doi.org/10.24432/C5K306 | Yes, with attribution. Useful for campaign/contact outcome rates (CRM opportunities). |
| IBM Transactions for AML (IBM/AML-Data) | Synthetic financial transactions with laundering labels | Repository Apache-2.0, **data CDLA-Sharing-1.0** (stated in the README). Sharing the data or modified data must keep CDLA-Sharing terms; computed results are not "data" under CDLA. | Yes, for derived parameters (amount and frequency shapes). Do not commit or redistribute the raw data. |
| CFPB Consumer Complaint Database | Real US consumer complaints (personal information removed) | Page says the data is "freely available for anyone to use, analyze, and build on". **No explicit licence** found on the CFPB or data.gov pages. CFPB: "not a statistical sample of consumers' experiences". | Probably yes for aggregate category/product mix only, labelled as US and non-representative. Flag: no explicit licence text. |
| GLEIF LEI data | Real legal-entity reference data | **CC0 1.0** with Terms of Use: no implied GLEIF endorsement, access only via the official service, no IP claims, Swiss law. | Licence allows it, but these are **real companies**; attaching them to synthetic people would mix real and fake data. Not needed in Phase 1. |
| Berka / PKDD'99 Financial | Czech bank data from the 1999 discovery challenge | **No licence or terms found** on relational.fel.cvut.cz or the original challenge page. | No, until a licence is confirmed. |

## Owner decision (2026-12-09)
The owner chose **UCI Bank Marketing and IBM AML only**. CFPB, GLEIF and Berka are not used.

## Rules if any dataset is used
1. Only aggregate parameters (rates, shapes, category shares) are derived and committed, with
   their source, licence, date and the derivation script. No record from any dataset is copied
   into synthetic data, and raw downloads stay out of git (under `var/`).
2. Representativeness: these datasets are Portuguese, US, Czech or fully synthetic, while the
   simulator defaults to an Indian retail context (INR). Derived parameters are labelled as
   such; synthetic outcomes still validate engineering only (handbook §7).
3. No outcome label from a dataset is used as a prediction feature.

## Sources
- https://archive.ics.uci.edu/dataset/222/bank+marketing
- https://github.com/IBM/AML-Data
- https://www.consumerfinance.gov/data-research/consumer-complaints/ and https://catalog.data.gov/dataset/consumer-complaint-database
- https://www.gleif.org/en/meta/lei-data-terms-of-use
- https://relational.fel.cvut.cz/dataset/Financial and https://sorry.vse.cz/~berka/challenge/pkdd1999/berka.htm

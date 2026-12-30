# Testing the OCR service (dev)

Give the service an `application_id`. It reads that applicant's offer letter, compares it with what the
application says, and saves a score from 0 to 100 in `agihan_ppn.ocrscore`.

## Before you start

- **The API key.** Ask the repo owner for it, privately. Do not put it in chat groups, Git or shared Postman collections.
- **Dev only.** The service is not on prod.
- **Every scored call overwrites `ocrscore`** for that application on dev.
- **The response and the logs contain names and IC numbers.** Do not paste them into tickets or chats.

## Test with Postman

Use the Postman desktop app.

| Setting | Value |
|---|---|
| Method | `POST` |
| URL | `https://myptv2dev.ptptn.gov.my/be/ocr` |
| Params | `application_id` = `12473519` |
| Headers | `X-Api-Key` = the key |
| Body | none |

If Postman reports a certificate error, turn off **SSL certificate verification** in its settings.

## Test with curl

Type the key when asked, so that it is not kept in your shell history:

```sh
read -rs OCR_KEY
curl -k -X POST -H "X-Api-Key: $OCR_KEY" "https://myptv2dev.ptptn.gov.my/be/ocr?application_id=12473519"
```

## Reading the response

Shortened example:

```json
{
  "application_id": 12473519,
  "ocrscore": "33.3",
  "updated_rows": 1,
  "method": "text",
  "extracted": { "level": "Diploma", "study_mode": "SEPENUH MASA" },
  "reference": { "level": "Diploma", "study_mode": "SEPENUH MASA" },
  "match": { "name": false, "level": true, "study_mode": true, "intake": null }
}
```

| Field | Meaning |
|---|---|
| `ocrscore` | matching fields ÷ fields that could be compared × 100; `null` if nothing could be compared |
| `updated_rows` | rows saved in `agihan_ppn`; normally 1, or 0 when `ocrscore` is `null` |
| `method` | `text` = the PDF has text, `image` = a scan |
| `extracted` | what was read from the letter |
| `reference` | what the application says |
| `match` | per field: `true` = same, `false` = different, `null` = could not be compared |

## Test cases

These applications were checked on dev on 29 December 2026. Dev data can change.

| # | Test | Expected |
|---|---|---|
| 1 | `12473519`: PDF with text | 200, `method` is `text`, score 33.3 or 40 |
| 2 | `12264598`: scanned letter of another person and course | 200, `method` is `image`, score 0 |
| 3 | `12331876`: nothing to compare | 200, `ocrscore` is `null`, `updated_rows` is 0, old score kept |
| 4 | `12331977`: file missing from the file server | 404 |
| 5 | `1`: not in `agihan_ppn` | 404 |
| 6 | `abc`, or no `application_id` | 400 |
| 7 | No `X-Api-Key`, or a wrong one | 401 |
| 8 | GET instead of POST | 405 |

**Low scores are normal here:** many files on dev are not the applicant's real offer letter.

### Testing a good match

1. On dev, submit a loan application with a real offer letter. Enter the same institution, programme, level,
   study mode and intake as the letter. The name and IC must be the applicant's own.
2. Call the service with the new application's id.
3. Expect a high score. For any field that is `false`, compare `extracted` with `reference`.

Use a letter only with its owner's permission.

## Check the saved score

On `myptptn@mypt8` (dev):

```sql
SELECT application_id, ocrscore, updated_at FROM agihan_ppn WHERE application_id = 12473519;
```

## Follow a run in Grafana

Open https://myptv2dev.ptptn.gov.my/grafana, then **Explore**, choose **Loki**, and run:

```
{namespace="mypt-be", app="ocr"} |= "application_id=12473519"
```

A good run shows `step=start`, `step=letter`, `step=extracted` and `step=done`. `step=failed` gives the reason.

## Problems

| You see | What to do |
|---|---|
| The address does not open | check that you are on a network that reaches `myptv2dev.ptptn.gov.my` |
| 401 | check the key for a missing character, or a space or `%` copied with it |
| 422 | the file is not a readable PDF, is over 20 MB, or has an unexpected path |
| 502 | the file server or ptgpu did not answer; try again, then check the log |
| 503 | four letters are already being read; try again shortly |
| 500 | check the log in Grafana and report the `application_id` and the time |

## Known limits

- "Ijazah Doktor Perubatan" and similar medical degrees are read as PhD, so the level can be wrongly marked different.
- An unclear letter can score slightly differently from one run to the next (case 1 above).
- `ptgpu` is shared with other systems. Please do not load-test without telling the owner.

## Reporting a wrong result

Send the `application_id`, the time, the field that is wrong, and what the letter really says for that field.
Leave out names and IC numbers.

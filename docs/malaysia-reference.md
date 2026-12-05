# Malaysia Ground Truth: Finance, Tax and Compliance

**Scope:** Malaysia only (MYR, LHDN/HASiL, RMCD/SST, KWSP, PERKESO, HRD Corp, Malaysian banks and payment rails, BM/English/Manglish). This file is the ground truth for every spec under `.kiro/specs/`. When a spec conflicts with this file, this file wins until someone re-verifies it.

**Last verified:** 2026-11-30.

**How to read it:**
- Every fact gives a source and the source's date or version. "Accessed 2026-11-30" means the page had no date of its own.
- **UNVERIFIED** means no official or reliable source was found in this pass. Treat it as a working assumption and do not hard-block on it.
- Rates and thresholds change often. Store them as dated config such as `rate_tables(effective_from, effective_to)`, never as constants in code.
- This file is not legal or tax advice. Before a rule is used for a filing, an accountant or tax agent signs it off.

---

## 1. LHDN MyInvois e-Invoice

### 1.1 Primary sources (all downloaded and read on 2026-11-30)
| Doc | Version / date | URL |
|---|---|---|
| e-Invoice Guideline | **v4.8, 30 Aug 2026** | https://www.hasil.gov.my/wp-content/uploads/IRBM-e-Invoice-Guideline.pdf |
| e-Invoice Specific Guideline | **v4.9, 7 Sep 2026** | https://www.hasil.gov.my/wp-content/uploads/IRBM-e-Invoice-Specific-Guideline.pdf |
| e-Invoice General FAQ | **updated 4 Sep 2026** | https://www.hasil.gov.my/wp-content/uploads/lhdnm-e-invoice-general-faqs.pdf |
| HASiL media release, "Ambang Pengecualian e-Invois Dinaikkan" | **30 Aug 2026** (HASiL/2026/08/30-44) | https://www.hasil.gov.my/wp-content/uploads/20260830-Kenyataan-Media-HASiL_AMBANG-PENGECUALIAN-E_INVOIS-DINAIKKAN.pdf |
| MyInvois SDK (codes, API) | accessed 2026-11-30 | https://sdk.myinvois.hasil.gov.my/ |

### 1.2 Phases, exemption threshold, relaxation
- **Phased mandatory dates.** Guideline v4.8, Table 1.1:
  - Phase 1: revenue above RM100m, from 1 Aug 2024.
  - Phase 2: above RM25m up to RM100m, from 1 Jan 2025.
  - Phase 3: above RM5m up to RM25m, from 1 Jul 2025.
  - Phase 4: up to RM5m, from 1 Jan 2026.
- **Exemption threshold is RM3,000,000, effective 1 Sep 2026.** The government raised it from RM1m to RM3m (HASiL media release, 30 Aug 2026). Guideline v4.8 §1.6.1(e) exempts "taxpayers with an annual turnover or revenue of less than RM3,000,000". This covers all taxpayer types, including individuals, partnerships, companies and co-operatives. Voluntary adoption is encouraged.
  - History: RM500k (Jun 2025), then RM1m (Dec 2025), then RM3m (Sep 2026).
- **The exemption does not apply (§1.6.10) if any of these is true:**
  - a non-individual shareholder has revenue of at least RM3m;
  - the business is a subsidiary of a holding company with revenue of at least RM3m;
  - a related company or joint venture partner (as defined in the Promotion of Investments Act 1986 s2) has revenue of at least RM3m.
- **How revenue is measured.**
  - Taxpayers in business in YA2022: use the YA2022 audited financial statements, or the tax return if there are no audited accounts.
  - If revenue reached RM3m in YA2023–YA2025: implement from **1 Jul 2026**.
  - If revenue first reaches RM3m in YA2026 or later: implement from **1 January of the second year after that YA**. Example: RM3.17m in YA2027 means implementation from 1 Jan 2029. (FAQ Q12–Q14.)
  - New businesses that do not meet the exemption criteria, such as a subsidiary of an e-invoicing group: implement from 1 Jul 2026 or from the date operations start.
- **Businesses between RM1m and RM3m that already issue e-invoices** may stop with no application, or continue voluntarily. Exempt businesses that never started face no compliance action. (FAQ Q15–Q19, 4 Sep 2026, as summarised by jomeinvoice.my. These Q numbers were not re-read in the PDF; **UNVERIFIED** detail.)
- **Interim relaxation for Phase 4** (Specific Guideline v4.9 Table 16.1 and §16.2): covers businesses with a 1 Jan 2026 or 1 Jul 2026 start, and runs **until 31 Dec 2027**. During relaxation a business may:
  - issue consolidated e-invoices for all transactions, including activities where consolidation is normally banned;
  - issue consolidated self-billed e-invoices;
  - put free text in the "Description" field;
  - refuse requests for individual e-invoices.

  The condition is that consolidated e-invoices are issued. While that holds, there is no prosecution under ITA s120 (§16.3).
- **Special Voluntary Disclosure Programme (SVDP)** runs **7 Jul 2026 to 31 Dec 2027** (§17). Disclosures use e-invoice version "SVDP 1.2" (no signature) or "SVDP 1.3" (signed). Consolidated e-invoices are submitted per month and must not be lumped across months.
- **Penalty for failing to issue an e-invoice.** ITA s120(1)(d): fine of RM200 to RM20,000, or up to 6 months' jail, or both, **per non-compliance** (FAQ Q41).
- **No e-invoice needed for** (Guideline §1.6.7): employment income, pension, alimony, zakat, some dividends, listed securities, certain share disposals, and qualifying donations.

### 1.3 Required data fields (Guideline v4.8, Appendix 1: 55 fields)
Mandatory unless marked otherwise:
- **Parties:** Supplier name; Buyer name.
- **Supplier details:**
  - TIN.
  - Registration / ID / passport number. Businesses give the **BRN**; SSM-registered entities give the **new 12-digit BRN only**. Malaysian individuals give MyKad or MyTentera; non-Malaysians give passport, MyPR or MyKAS.
  - SST registration number (mandatory for SST registrants).
  - Tourism Tax registration number (mandatory for tourism tax registrants).
  - e-mail (optional).
  - **MSIC code** (5 digits).
  - Business activity description.
- **Buyer details:** TIN; registration / ID / passport number; SST registration number (if registered); e-mail (optional).
- **Address and contact:** Supplier and Buyer address; Supplier and Buyer contact number.
- **Invoice details:**
  - e-Invoice version.
  - e-Invoice type.
  - e-Invoice code / number (internal reference).
  - Original e-Invoice reference (the IRBM UID). Required for credit, debit and refund notes.
  - e-Invoice date and time. This must be the **current** date and time.
  - Issuer's digital signature (with an intermediary, the intermediary's certificate).
  - Currency code.
  - Exchange rate, where the currency is not MYR.
  - Frequency of billing (optional).
  - Billing period (optional).
- **Lines and totals:**
  - Classification.
  - Description.
  - Unit price.
  - Tax type.
  - Tax rate, where applicable.
  - Tax amount.
  - Tax-exemption details and amount exempted, if an exemption applies.
  - Subtotal.
  - Total excluding tax.
  - Total including tax.
  - Total payable amount.
  - Optional: total net amount, rounding amount, total taxable amount per tax type, quantity, measurement, discount, fee or charge.
- **Payment (all optional):** payment mode, supplier bank account, payment terms, prepayment amount, date and reference, bill reference number.
- **Annexure:** the Customs Form 1/9 reference number is mandatory for imports and exports. Shipping recipient, incoterms, tariff code, FTA information, Customs Form 2 and country of origin are optional.

**Field-level rules from the SDK, Invoice v1.1** (https://sdk.myinvois.hasil.gov.my/documents/invoice-v1-1/, accessed 2026-11-30):
- **TIN:** at most 14 characters.
- **Registration schemeID:** one of `NRIC|BRN|PASSPORT|ARMY`. NRIC, PASSPORT and ARMY allow up to 12 characters; BRN up to 20.
- **SST number:** up to 35 characters. Up to **2 numbers separated by `;`**. Only `-` and `;` are allowed as special characters. Use `NA` if not registered.
- **Tourism tax (TTX):** up to 17 characters, or `NA`.
- **MSIC:** exactly 5 digits. Business activity description: up to 300 characters.
- **Contact number:** E.164 format, up to 20 characters (for example `+60123456789`). The buyer may use `NA` on consolidated e-invoices.
- **Date and time:** UTC, `YYYY-MM-DD` and `HH:MM:SSZ`.
- **Currency:** ISO 4217 (`MYR`). Exchange rate is `0.00` when not applicable.
- **Tax type code:** 2 characters. **Classification code:** 3 characters (list `CLASS`).
- **Address:** line 0 up to 150 characters (`NA` allowed); city up to 50 characters, mandatory; state is a **state code** (`17` for not applicable or consolidated); country is ISO alpha-3 (`MYS`).
- **e-Invoice number:** up to 50 characters.

### 1.4 Code tables (SDK, accessed 2026-11-30)
- **e-Invoice types:**
  - `01` Invoice
  - `02` Credit Note
  - `03` Debit Note
  - `04` Refund Note
  - `11` Self-billed Invoice
  - `12` Self-billed Credit Note
  - `13` Self-billed Debit Note
  - `14` Self-billed Refund Note
- **Tax types:**
  - `01` Sales Tax
  - `02` Service Tax
  - `03` Tourism Tax
  - `04` High-Value Goods Tax
  - `05` Sales Tax on Low Value Goods
  - `06` Not Applicable
  - `E` Tax exemption
- **Payment modes:**
  - `01` Cash
  - `02` Cheque
  - `03` Bank Transfer
  - `04` Credit Card
  - `05` Debit Card
  - `06` e-Wallet / Digital Wallet
  - `07` Digital Bank
  - `08` Others
- **State codes:**
  - `01` Johor
  - `02` Kedah
  - `03` Kelantan
  - `04` Melaka
  - `05` Negeri Sembilan
  - `06` Pahang
  - `07` Pulau Pinang
  - `08` Perak
  - `09` Perlis
  - `10` Selangor
  - `11` Terengganu
  - `12` Sabah
  - `13` Sarawak
  - `14` WP Kuala Lumpur
  - `15` WP Labuan
  - `16` WP Putrajaya
  - `17` Not Applicable
- **Classification codes** run `001` to `045`. The ones SusunAI will use most:
  - `004` Consolidated e-Invoice
  - `006` Disbursement
  - `007` Donation
  - `008` e-Commerce, e-Invoice to buyer
  - `016` Interest and financing
  - `017` Internet subscription
  - `022` **Others** (the default for most SME purchases)
  - `025` Motor vehicle
  - `027` Reimbursement
  - `028` Motor vehicle rental
  - `030` Repair and maintenance
  - `034` Self-billed, importation of goods
  - `035` Self-billed, importation of services
  - `036` Self-billed, others
  - `037` Self-billed, monetary payment to agents
  - `044` Vouchers, gift cards and loyalty points

  There is **no "entertainment" classification code**. Entertainment is a tax-deductibility tag, not an e-invoice classification.
- **MSIC:** 5-digit numeric. `00000` means "NOT APPLICABLE". A full JSON list is at `https://sdk.myinvois.hasil.gov.my/files/MSICSubCategoryCodes.json`.

### 1.5 TIN, generic TINs, BRN, NRIC
- **Individual TIN:** prefix `IG` (FAQ Q32). Old `SG`/`OG` prefixes map to `IG` with the same digits. Sources disagree on the number of digits (9–11); **UNVERIFIED**.
- **Non-individual TIN prefixes:** `C` company, `D` partnership, `F` association, `PT` LLP, and others. Since about 2023 a trailing `0` is appended to non-individual TINs (worldfirst.com, airwallex.com, sql.com.my). Exact lengths are **UNVERIFIED**.
- **The authoritative check is the MyInvois "Validate Taxpayer's TIN" API, which takes TIN + ID type + ID value.** Do not rely on regex alone.
- **General TINs** (Specific Guideline v4.9, Appendix 1):
  - `EI00000000010` General public:
    - a Malaysian individual who gives only MyKad or MyTentera;
    - a non-Malaysian who gives only MyPR or MyKAS;
    - **the Buyer TIN in a consolidated e-invoice**;
    - the Supplier TIN in a consolidated self-billed e-invoice.
  - `EI00000000020` Foreign buyer or foreign shipping recipient: a passport-only buyer, or an export with no foreign TIN.
  - `EI00000000030` Foreign supplier: a passport-only supplier, or an import with no foreign TIN. Used in self-billed e-invoices.
  - `EI00000000040` Government, state, local and statutory bodies, and exempt institutions with no TIN. Use BRN `NA` (FAQ Q34).

### 1.6 Consolidated and self-billed e-invoices; per-transaction rules
- **Consolidated e-invoice.** Used when the buyer does not want an e-invoice. The supplier gives a normal receipt, then submits one consolidated e-invoice per month **within 7 calendar days after month end** (Specific Guideline §3.6.2), using classification `004`.
- **Submission limits:** 5MB per submission, 100 documents per submission, 300KB per document (§3.6.4).
- **Consolidation is banned** (outside the relaxation period, §3.7.2) for:
  - motor vehicle sales;
  - flight tickets;
  - construction contracts;
  - payouts to betting winners;
  - payments to agents, dealers and distributors;
  - **any single transaction above RM10,000** (from 1 Jan 2026);
  - electricity (from 1 Jan 2026).

  Luxury goods are on hold.
- **Self-billed e-invoice (the buyer issues it)** (§8.3) is required for:
  - payments to agents, dealers and distributors;
  - **goods or services from foreign suppliers**. This includes foreign SaaS such as OpenAI or AWS when billed from abroad;
  - profit distribution;
  - e-commerce;
  - betting payouts;
  - **transactions with individuals not in business**;
  - interest, with exceptions;
  - insurance claims;
  - capital reduction and redemptions.

  Consolidation of self-billed e-invoices is allowed only for individuals not in business, interest paid to the public, certain insurance payouts, and overseas branches (§3.6.5).
- **Employee expense claims** (§7.4): a business may use an e-invoice **issued in the employee's name, or existing receipts**, as proof of expense when it was not practical to get one in the employer's name. Overseas expenses need no self-billed e-invoice. This holds only if the employee acted on the employer's behalf. *This is the rule the Chaser uses for staff receipts.*

### 1.7 Validation, UID, QR, rejection and cancellation
- **Validation** is near real-time. A validated e-invoice gets an **IRBM Unique Identifier Number**, the date and time of validation, and a **validation link**. The supplier must embed a **QR code** that resolves to the validation link on the visual copy shared with the buyer (Guideline v4.8 §2.3.3 and §2.4).
- **72-hour window.** From the time of validation:
  - the buyer may request rejection, with a reason;
  - the supplier may cancel, with a reason.

  After 72 hours there is no cancellation. Any correction is then made by credit, debit or refund note (§2.3.6 and §2.4.5).
- The format of the UID and QR URL is **UNVERIFIED**. Store both as opaque strings.

### 1.8 API: sandbox, production, intermediaries
- **Hosts** (SDK FAQ, accessed 2026-11-30):
  - Production API and identity: `api.myinvois.hasil.gov.my`.
  - Sandbox: `preprod-api.myinvois.hasil.gov.my`. Sandbox portal: `preprod.myinvois.hasil.gov.my`.
  - Sandbox credentials are requested from `sdkmyinvois@hasil.gov.my`.
- **Intermediary** (for example, an ERP or SusunAI acting for a taxpayer): use the "Login as Intermediary System" API with `onbehalfof` set to the taxpayer's TIN. The taxpayer must grant the intermediary permission in the MyInvois portal. With an intermediary, the document is signed with the intermediary's certificate.
- **Rate limits** (SDK "Integration Practices"): login APIs allow 12 requests per minute per client ID; Submit Documents allows 100 requests per minute. HTTP 429 means the limit was exceeded.
- **Formats:** UBL 2.1 in XML or JSON (FAQ Q2). The portal also offers an Excel batch upload.

### 1.9 What a buyer needs to claim a tax deduction
- **LHDN position (FAQ Q4, 4 Sep 2026):** "Yes, taxpayers can continue to claim tax deductions … using existing documentation until such time the legislation has been amended." **A validated e-invoice is not currently a legal condition for deduction.**
- Buyers may receive normal receipts from suppliers that are exempt or not yet in scope (Guideline v4.8 §1.5 and §1.6.2).
- No Budget 2027 or Finance Bill 2026 (tabled 16 Nov 2026) measure was found that ties deductibility to e-invoices (**UNVERIFIED**: no full read of Finance Bill 2026).

---

## 2. SST (Sales Tax and Service Tax), RMCD

Sources:
- MySST "Background", **last updated 19 Jul 2026**: https://mysst.customs.gov.my/background/
- MySST Service Tax FAQ, accessed 2026-11-30: https://mysst.customs.gov.my/faq-services-tax/
- MOF, "Expansion of SST scope", Jun 2025: https://mof.gov.my/portal/pdf/siaran-media/expansion-sst-scope.pdf
- BDO, "SST updates", 6 Jan 2026: https://www.bdo.my/en-gb/insights/tax/sales-and-service-tax-sst/sales-tax-and-service-tax-sst-jan-2026
- KPMG, Budget 2027 TaxNewsFlash, Oct 2026: https://kpmg.com/us/en/taxnewsflash/news/2026/10/tnf-malaysia-proposed-tax-measures-in-2027-budget.html

### 2.1 Rates
- **Sales tax rates** (on goods made in or imported into Malaysia; MOF, Jun 2025):
  - **5%** or **10%**.
  - **0%** on essentials: rice, flour, chicken, fish, vegetables, local fruit, milk, cooking oil, medicine, books, and similar.
  - Specific rates for some goods.
  - Since 1 Jul 2025, some discretionary goods moved from 0% to 5% (imported fruit, salmon, industrial machinery) or to 10%.
- **Service tax: 8% standard, since 1 Mar 2024.** The 6% rate applies to:
  - **F&B, telecommunications, parking and logistics**;
  - **since 1 Jul 2025, the expanded scope**:
    - construction: **6%**;
    - financial services (fee or commission based): **8%**;
    - private healthcare for non-citizens: **6%**;
    - education (private schools charging more than RM60k a year in fees; higher education for non-citizens): **6%**;
    - beauty services: **8%**;
    - **rental or leasing: 8% from 1 Jul 2025, reduced to 6% from 1 Jan 2026** (MySST Background and BDO). Note: the MySST FAQ still says 8%. BDO said the amending order was not yet gazetted in Jan 2026. Treat it as **6%, but confirm the gazette**.
- **Credit and charge cards:** **RM25** per card per year (specific rate).
- **Budget 2027 (tabled 9 Oct 2026):** proposes cutting service tax on **elderly care** from 8% to 6% from **1 Jan 2027**. VATupdate's wording suggests a general cut, which conflicts with KPMG and is treated as wrong. **Proposal only. UNVERIFIED as enacted.**

### 2.2 Registration thresholds (12-month test, looking back or forward)
- **Sales tax (manufacturers and subcontractors): RM500,000** (MySST Background).
- **Service tax:**
  - general: **RM500,000** (MOF, PwC). UNVERIFIED on the official page; the MySST FAQ only gives the method.
  - F&B: RM1,500,000 (MySST FAQ mentions RM1.5m for university cafeterias. The general F&B threshold is **UNVERIFIED**).
  - construction: RM1,500,000.
  - private healthcare: RM1,500,000.
  - beauty: RM500,000.
  - rental or leasing: RM500,000 at launch (MOF, Jun 2025), with the MSME exemption threshold raised from RM1m to **RM1.5m** on 1 Jan 2026 (BDO).
  - Category-level thresholds besides those cited are **UNVERIFIED**.
- **B2B exemptions** exist for several of the new categories to avoid cascading tax (MOF, Jun 2025).
- **Construction:** contracts signed before 1 Jul 2025 are exempt until **30 Jun 2027** (BDO, Jan 2026).

### 2.3 SST registration number format
- **Example formats:**
  - `W10-1808-32000464` (TM e-invoice form sample);
  - `W10-1808-30000001` (RMCD manual, as cited by a commercial guide).

  The pattern is a letter, 2 digits, 4 digits and 8 digits, 17 characters with hyphens. Sales tax numbers may use other leading letters. **UNVERIFIED as a universal format.**
- **MyInvois accepts:** up to 35 characters, up to 2 numbers separated by `;`, or `NA`. Agents must accept any value that fits the MyInvois rule and flag only non-conforming values as Amber.

### 2.4 What an SST invoice must show
- **MySST FAQ:**
  - invoices must contain "prescribed particulars";
  - they must be in **BM or English**;
  - they may be hard copy or electronic.
- **Particulars commonly listed** (Service Tax Regulations 2018; **UNVERIFIED**, the regulation text was not read):
  - invoice serial number and date;
  - the registered person's name, address and **SST registration number**;
  - the customer's name and address;
  - a description of the service or goods;
  - the amount excluding tax;
  - the **tax rate and the amount of tax, shown separately for each rate**;
  - the total including tax.
- A MyInvois e-invoice that includes all the SST particulars can serve as the SST invoice (commercial guidance; **UNVERIFIED**).

### 2.5 Filing and payment
- **Return:** **SST-02**, filed every **2 months** (taxable period). A different period, such as one aligned to the financial year end, needs DG approval.
- **Due date:** **the last day of the month after the taxable period ends**. A return is required even if no tax is due (MySST FAQ).
- **Late payment penalty** on unpaid tax (MySST FAQ):
  - first 30 days: **10%**;
  - second 30 days: **15%**;
  - third 30 days: **15%**;
  - **maximum 40%**.
- **Records:** keep for **7 years**, in **BM or English**, and **in Malaysia unless the DG permits otherwise** (MySST FAQ). See §10 on hosting.
- **Imported services:** Malaysian businesses receiving taxable services from abroad must self-account service tax (form SST-02A). Threshold and mechanics: **UNVERIFIED**.

---

## 3. Income tax deductibility for SMEs

- **Corporate rates for YA2026** (secondary sources: info-tech.com.my, arnifi.com, 2026): for qualifying SMEs, **15%** on the first RM150,000, **17%** on RM150,001–RM600,000, and **24%** above that. Budget 2027 / Finance Bill 2026 propose lower SME rates from YA2027 (**proposal**).
- **Form C** is due **7 months after the financial year end**.
- **CP204 instalments:** the deadline of the 15th of each month is **UNVERIFIED**. Sources conflict between the 15th and month end; confirm on the MyTax / hasil.gov.my CP204 page.
- **Entertainment** (Public Ruling 4/2015; ITA s39(1)(l); confirmed via CTIM copy and PwC alert; **no 2026 revision found**):
  - Allowable entertainment is restricted to **50%**.
  - **100%** is allowed for the provisos (i) to (viii) categories, for example:
    - entertainment for **employees** (staff meals, annual dinner);
    - promotional samples and gifts carrying the company logo;
    - product launches open to customers;
    - entertainment that is the business itself (for example, a restaurant);
    - cultural or sporting events open to the public;
    - entertainment to promote sales provided by the business;
    - leisure and entertainment facilities for employees.
  - Since YA2014 the "entertainment" definition includes promotional gifts.
  - **Gifts to clients without a logo (hampers, wedding gifts) are 50% or 0%: UNVERIFIED in detail; flag for the accountant.**
- **Non-deductible (ITA s39; general; UNVERIFIED in detail):**
  - capital expenditure (claim capital allowances instead);
  - private or domestic expenses;
  - fines and penalties (including SST and e-invoice penalties and late-payment interest to the government);
  - income tax itself;
  - donations unless approved under s44(6);
  - employer EPF contributions above **19%** of remuneration;
  - leased private car rental above the cap;
  - payments to non-residents where withholding tax was not remitted.
- **Capital allowances (CA).**
  - **Small value assets** (Public Ruling **No. 4/2026, 30 Sep 2026**, which replaces PR 3/2021):
    - **100% CA** for assets costing **up to RM2,000 each**;
    - total capped at **RM20,000 per YA for non-MSME companies and LLPs**, with **no cap for MSMCs**.
    - Budget 2027 proposes **RM3,000 per asset and RM30,000 cap from YA2027** (KPMG Budget 2027, Oct 2026; **proposal**).
  - **Other rates** (initial and annual allowance; plant 20% + 14%, ICT, vehicles): **UNVERIFIED** in this pass. Leave CA computation to the accountant.
  - **Policy:** the Auditor flags purchases above RM2,000 as possible capital items (Amber).
- **Record keeping.**
  - Keep **at least 7 years**. Sources: ITA s82 and the record-keeping Public Rulings (PR 4/2000 companies, PR 5/2000 individuals and partnerships, with revisions; 7 years for businesses). The Companies Act 2016 **s245** also requires 7 years after the transaction completes.
  - Records may be **electronic**, but **original source documents (invoices, receipts) must be retained** when kept on computer (PR 4/2000).
  - Records must be **producible in Malaysia** at the registered office on request.
  - Companies Act s245 also requires entries to be made **within 60 days** of the transaction (secondary source: kaizencpa.com).
  - The exact conditions for keeping company records outside Malaysia under s245(5) are **UNVERIFIED**.
- **Valid supporting documents:**
  - a validated e-invoice, or a supplier invoice or receipt with supplier identity, date, description and amount;
  - payment proof (bank statement or DuitNow slip). Payment proof alone is weak; pair it with an invoice or receipt;
  - for staff claims: an e-invoice in the employee's name, or receipts (Specific Guideline §7.4);
  - for foreign purchases: the foreign invoice, plus a self-billed e-invoice if the business is within the e-invoice mandate.

---

## 4. Payroll statutory contributions

| Scheme | Rate (current) | Who pays | Ceiling / base | Due | Source |
|---|---|---|---|---|---|
| **EPF/KWSP**, Malaysian <60 | Employee **11%**; employer **13%** (wages ≤RM5,000) or **12%** (>RM5,000). If a bonus takes a month's wages above RM5,000 for someone normally ≤RM5,000, the employer still pays 13% | Both | Third Schedule wage bands | **15th of the following month**. If the 15th falls on a weekend or holiday, payment on the next working day is not penalised | kwsp.gov.my mandatory contribution page; Third Schedule (1 Oct 2025 version) |
| EPF, ≥60 / PR / special categories | Varies (for example 5.5% / 6.5% for Part A members aged 60+) | Both | | 15th | **UNVERIFIED** detail; use the KWSP Third Schedule tables |
| **EPF, non-Malaysian employees** | **2% employee + 2% employer, mandatory since 1 Oct 2025** (under age 75). The government kept 2% (MoF, 23 Oct 2026) | Both | | 15th | Crowe (2025); NST and Bernama (Oct 2026) |
| **SOCSO/PERKESO** Cat. 1 (employment injury + invalidity) | Employer **1.75%**; employee **0.5%** | Both | **RM6,000/month since 1 Oct 2024** | **15th of the following month**. Late interest **6% a year**, daily; minimum RM5 | perkeso.gov.my contribution-rate and contribution-payment pages; 2025 booklet |
| SOCSO Cat. 2 (60+, or first employed at 55+) | Employer **1.25%** (employment injury only) | Employer | RM6,000 | 15th | Secondary (web.hr 2026). **UNVERIFIED** on the official page |
| **EIS/SIP** | **0.2% employee + 0.2% employer** | Both | RM6,000 | 15th (same as SOCSO; **UNVERIFIED** as a separate rule) | PERKESO leaflet |
| **LINDUNG 24 Jam (SKBBK)**, non-occupational accident cover | **0.75% employee from 1 Jun 2026** (years 1–2), then 1.00% (years 3–5), then 1.25% (year 6 on). Employer pays nothing but deducts and remits. Opt-out window for local employees was **13 Jul–31 Aug 2026** | Employee | RM6,000 (maximum RM45/month in phase 1) | With SOCSO | PERKESO FAQ (via search); iMoney (15 Jun 2026, updated 27 Aug 2026). Whether contributions became voluntary after Jul 2026 is **UNVERIFIED** |
| **PCB/MTD** (tax deducted from salary) | Per the LHDN schedule or computerised calculation | Employee (employer withholds) | | **15th of the following month**, via **e-PCB Plus** (MyTax). e-PCB Plus replaced e-PCB, e-Data PCB and e-CP39 in Jan 2025 | hasil.gov.my payment page; Malay Mail (8 Jan 2025) |
| **HRD Corp levy** | **1%** of monthly wages, mandatory for **10 or more Malaysian employees**. **0.5%**, optional, for 5–9 | Employer | Basic wage + fixed allowances; Malaysians and PRs only | Monthly. The **15th** deadline is **UNVERIFIED** | hrdcorp.gov.my Registered Employers page |
| **Foreign worker levy** | Not researched | | | | **UNVERIFIED** |

**For Treasury:** every month, model a single "statutory outflow" on the **15th** (EPF + SOCSO + EIS + SKBBK + PCB + HRD). Adjust the date for weekends and holidays in the employer's state (§11). Model SST-02 on the **last day of the month after each 2-month period**.

---

## 5. Payments and banking

- **DuitNow transfer**, real-time via PayNet RPP:
  - The recipient reference field holds **up to 140 characters** since 21 Mar 2021. It was previously 40. Statements also carry an **End-to-End ID of 35 characters** (HSBC Malaysia notice, 2021; Bank Islam DuitNow file specification).
  - Slips typically show:
    - date and time;
    - bank reference number (for example, HLB `20231021HLBBMYKL010ORM23523606`: date, then BIC, then serial);
    - amount;
    - beneficiary name;
    - masked beneficiary account or proxy (mobile, NRIC, BRN);
    - beneficiary bank;
    - **Recipient Reference**;
    - "Other Payment Details";
    - service charge;
    - status ("Successful" / "Berjaya").

    (Scribd sample slips; **illustrative only. Field labels vary by bank.**)
- **DuitNow QR:** the merchant name and amount come from the QR. The PayNet QR spec has an RRN/Ref-1 field (≤20 characters) that is **required for JomPAY QR**, not DuitNow (docs.developer.paynet.my).
- **JomPAY:** pays a Biller Code with Ref-1 (customer or account number) and optional Ref-2. Exact lengths are **UNVERIFIED**.
- **FPX:** online banking debit for e-commerce. Limits and receipt fields are **UNVERIFIED**.
- **Cash rounding (BNM, 1 Apr 2008, still in force; MOF said in Sep 2025 there is no plan to review it):**
  - the **total bill** (including tax), not each item, is rounded to the nearest 5 sen;
  - a bill ending in 1, 2, 6 or 7 sen rounds **down**;
  - a bill ending in 3, 4, 8 or 9 sen rounds **up**.

  A 2016 BNM statement applied rounding to all over-the-counter payments, cash or not. Current practice is mostly cash only. The Auditor must allow a **±RM0.02** difference between receipt total and payment amount, and record it in the MyInvois "Rounding Amount" field.
- **Bank statement CSV and Excel formats (Maybank, CIMB, Public Bank, RHB, Hong Leong, AmBank, Bank Islam): ALL UNVERIFIED.** No public specification was found. Maybank2u's personal monthly statement is a PDF download.

  Working assumptions to confirm with real samples:
  - date as `DD/MM/YYYY` (sometimes `DD-MMM-YYYY` or `DD MMM YYYY`);
  - columns Date / Description (or Transaction Description) / Reference(s) / Debit (Withdrawal) / Credit (Deposit) / Balance;
  - multi-line descriptions that carry the DuitNow sender or recipient name and Recipient Reference;
  - amounts with thousands commas and sometimes `DR`/`CR` suffixes;
  - header rows above the table.

  **Action:** collect anonymised samples per bank and build per-bank parsers with fixture tests.

---

## 6. Identifiers and formats (with regexes)

| Item | Format | Regex (anchored) | Status / source |
|---|---|---|---|
| SSM BRN, **new** (from 11 Oct 2019) | 12 digits: `YYYY` registration year, then `TT` entity type, then `NNNNNN` | `^(19\|20)\d{2}(0[1-6])\d{6}$` | Structure: SSM / Borneo Post 2019. Entity codes: 01 local company, 02 foreign company, 03 business, 04 LLP, 05 foreign LLP, 06 professional LLP. Codes 05–06 come from one source (Emerhub) and are partly **UNVERIFIED** |
| SSM company number, **old** | 1–7 digits, hyphen, check letter (for example `1234567-A`) | `^\d{1,7}-[A-Z]$` | dnh.com.my. Old business-name numbers use other patterns (for example `JM0123456-X`): **UNVERIFIED**. MyInvois wants the **new** BRN |
| MyKad NRIC | `YYMMDD-PB-###G` (12 digits). PB is the place-of-birth code. The last digit is odd for male, even for female | `^\d{2}(0[1-9]\|1[0-2])(0[1-9]\|[12]\d\|3[01])-?\d{2}-?\d{4}$` | **UNVERIFIED** (JPN not checked). Store without hyphens (MyInvois NRIC ≤12 characters) |
| LHDN TIN, individual | `IG` + digits | `^IG\d{9,11}$` | **UNVERIFIED** length. Validate via the API |
| LHDN TIN, non-individual | Prefix (`C`, `D`, `F`, `PT`, `TA`, …) + digits, often ending in `0` | `^[A-Z]{1,2}\d{8,12}$` (≤14 characters) | **UNVERIFIED** (loose). Validate via the API |
| General TIN | `EI000000000{1..4}0` | `^EI00000000(010\|020\|030\|040)$` | Specific Guideline v4.9, App. 1 |
| SST number | Letter, 2 digits, 4 digits, 8 digits | `^[A-Z]\d{2}-\d{4}-\d{8}$` | **UNVERIFIED**. Hard rule = MyInvois: `^(NA\|[A-Z0-9-]{1,35}(;[A-Z0-9-]{1,35})?)$` with total ≤35 |
| Tourism tax number | ≤17 characters, hyphens only | `^(NA\|[A-Z0-9-]{1,17})$` | SDK invoice v1.1 |
| MSIC | 5 digits | `^\d{5}$` (`00000` means not applicable) | SDK |
| Classification code | 3 digits, 001–045 | `^0(0[1-9]\|[1-3]\d\|4[0-5])$` | SDK (list may grow; read it from the code table) |
| Tax type | | `^(0[1-6]\|E)$` | SDK |
| e-Invoice type | | `^(0[1-4]\|1[1-4])$` | SDK |
| State code | | `^(0[1-9]\|1[0-7])$` | SDK |
| Phone, E.164 (what MyInvois wants) | `+60` then mobile `1x…` or landline | `^\+60(1\d{8,9}\|[3-9]\d{7,8})$` | E.164 from the SDK. Number lengths are **UNVERIFIED** (mobile 011 has 8 digits after the prefix; others 7) |
| Phone, local form | `01x-xxx xxxx`, `03-xxxx xxxx` | strip spaces and hyphens, then `^0(1\d{8,9}\|[3-9]\d{7,8})$` | As above |
| Postcode | 5 digits | `^\d{5}$` | Postcode-to-state ranges (01–02 Perlis, 05–09 Kedah, 10–14 Penang, 15–18 Kelantan, 20–24 Terengganu, 25–28/39/49/69 Pahang, 30–36 Perak, 40–48/63/68 Selangor, 50–60 KL, 62 Putrajaya, 70–73 N. Sembilan, 75–78 Melaka, 79–86 Johor, 87 Labuan, 88–91 Sabah, 93–98 Sarawak): **UNVERIFIED**. Use them only as a hint against the state code |
| Amount (MYR) | `RM1,234.56`, `RM 1234.50`, `MYR` | `^(RM\|MYR)\s?-?\d{1,3}(,\d{3})*(\.\d{2})?$` | Practice |
| Date (MyInvois) | `YYYY-MM-DD` UTC + `HH:MM:SSZ` | `^\d{4}-\d{2}-\d{2}$`, `^\d{2}:\d{2}:\d{2}Z$` | SDK |

---

## 7. Receipts and invoices in practice

*Observed practice, not law. Use these lists for extraction prompts and test fixtures.*
- **BM and English keywords:**
  - Resit / Receipt / Resit Rasmi (Official Receipt)
  - Invois / Invoice / Invois Cukai (Tax Invoice)
  - Bil / Bill
  - Nota Kredit (Credit Note) / Nota Debit (Debit Note)
  - Sebut Harga (Quotation)
  - Pesanan Belian (Purchase Order, PO)
  - Nota Hantaran / DO (Delivery Order)
  - Jumlah (Total) / Jumlah Besar (Grand Total)
  - Jumlah Kecil (Subtotal)
  - Cukai (Tax) / Cukai Jualan (Sales Tax) / Cukai Perkhidmatan (Service Tax) / SST 6% / SST 8% / "Service Tax 8%" / "Service Charge 10%"
  - Penggenapan (Rounding) / "Rounding Adj"
  - Tunai (Cash) / Baki (Change, Balance)
  - Tarikh (Date) / Masa (Time)
  - No. Pendaftaran / No. Syarikat (Company No.) / "(1234567-A)" or "202301012345 (1234567-A)" printed after the company name
  - No. SST / SST Reg No.
  - TIN
  - Terima Kasih (Thank you)
  - "Barang yang dibeli tidak boleh dipulangkan" (goods sold are not returnable)
- **Service charge** of 10% (restaurants and hotels) is **not tax**. Keep it separate from SST.
- **Date formats:** `DD/MM/YYYY`, `DD-MM-YYYY`, `DD.MM.YY`, `12 Nov 2026`. **Never assume MM/DD.**
- **BM month abbreviations:** Jan, Feb, **Mac**, Apr, **Mei**, Jun, **Jul**, **Ogos**, Sep, **Okt**, Nov, **Dis**.
- **Merchant types common in SME expenses:**
  - petrol stations (Petronas, Shell, BHPetrol, Petron, Caltex);
  - tolls (Touch 'n Go / PLUS);
  - parking;
  - mamak and kopitiam restaurants;
  - convenience stores (7-Eleven, KK Mart, 99 Speedmart, Mydin);
  - hardware stores;
  - Grab, Lalamove;
  - Shopee and Lazada (which issue e-invoices to buyers);
  - telcos (Maxis, CelcomDigi, U Mobile, Unifi);
  - TNB electricity;
  - water (Air Selangor and others).
- **Tax invoice vs simple receipt:**
  - A **tax invoice** shows the supplier's legal name, BRN, SST number, buyer name and address, invoice number, date, line items, tax rate and tax amount per rate, and total.
  - A **simple receipt** (thermal printout) often has only the merchant name, sometimes the BRN, date, items and total, sometimes with "SST incl.".
  - From an in-scope supplier, a **validated e-invoice** also carries the IRBM UID and a QR code.
  - Exempt suppliers (below RM3m) will keep issuing ordinary receipts. These remain valid proof of expense (Guideline v4.8 §1.6.2).

---

## 8. Accounting software import formats

| Software | What can be imported | Source (accessed 2026-11-30) | Notes |
|---|---|---|---|
| **Bukku** | **Batch invoices** (credit and cash) via Simple and Extended templates; **contacts** (Excel, ≤1,000 per file); products and services; chart of accounts; **opening balances** (separate templates for account balance, stock, outstanding invoices, outstanding bills) | intercom.help/bukku articles 13782616, 11821397, 11938418, 8389145 | Templates are downloaded inside the app and their columns are not published. Import contacts and products before invoices. A batch import for ordinary **bills** (not opening balances) is **UNVERIFIED**. Bukku also has an API: **UNVERIFIED** |
| **AutoCount Accounting** | Import from Excel: stock item, price book, **Cash Book Entry, Journal Entry, AR/AP invoice, AR/AP debit and credit notes, AR/AP payment**, debtor and creditor | wiki.autocountsoft.com "Import From Excel" (pages cover v1.8–2.1) | Copy and paste the template range with headers. Templates ship with the installer. Column layouts are **UNVERIFIED** |
| **SQL Accounting (eStream)** | "SQL Acc XLS n MDB Import" (Excel or Access). **Free for files under 100 records.** Also a Text Import (document codes such as `SL_IV` for sales invoice) and an XML Import (~95% of modules) | wiki.sql.com.my; docs.sql.com.my | Column layouts are **UNVERIFIED** |
| **Xero** | **Bank statement CSV**: the user maps columns to Transaction Date / Amount / Payee / Description / Reference. **Invoices and bills CSV templates**: download from Xero. Also a precoded bank statement CSV | central.xero.com "Import a precoded CSV bank statement"; "Import bills and credit notes" | Template headers (`*ContactName`, `*InvoiceNumber`, `*InvoiceDate`, `*DueDate`, `*Description`, `*Quantity`, `*UnitAmount`, `*AccountCode`, `*TaxType`) are from memory and **UNVERIFIED**. Xero MY tax rates must map to SST |

**Design implication:** the close pack must not hard-code column layouts until real templates have been collected from each product. Keep the export mapping in versioned config files.

---

## 9. Collections and communication constraints

- **Consumer Credit Act 2025 (Act 873):** passed in Jul 2025 and reported as enacted by Jan 2026. It regulates **consumer credit providers and debt collection agencies**:
  - collection agencies must be registered;
  - **harassment is prohibited**, including threats, intimidation of the debtor or family, and public shaming online.

  (The Star, 1 Sep 2025; Sinar Daily, Jan 2026.) An SME chasing its **own** B2B invoices is probably not a "debt collection agency". Commencement and scope are **UNVERIFIED**.
- **Penal Code** offences such as criminal intimidation can apply to abusive chasing. Section references (s503/s506/s507A) are **UNVERIFIED**.
- **Chaser policy regardless of law:**
  - polite tone;
  - business hours in the recipient's state, respecting its weekend;
  - no contact with third parties (family, employer) about the debt;
  - no public posting;
  - opt-out honoured for non-essential messages.
- **Letter of Demand (LOD) norms** (practice; **UNVERIFIED**):
  - issued by the creditor or a lawyer;
  - states the amount, the basis, and a deadline (commonly **7–14 days**);
  - warns of legal action.

  The Chaser may draft a creditor-issued "final reminder / notice of demand". A lawyer's LOD is a human decision (Red).
- **Late-payment interest:** there is no general statutory late-payment interest for commercial invoices. Interest applies only if the **contract or invoice terms** provide for it. Court judgment interest (commonly cited as 5% a year) is **UNVERIFIED**.
- **CIPAA 2012** (in force 15 Apr 2014) covers **construction contracts only**:
  - the payment response is due **10 working days** after a payment claim;
  - pay-when-paid clauses are void (s35);
  - adjudication runs to fixed timelines.

  (DLA Piper, Mar 2025; AIAC.) Apply it only to construction-sector tenants.
- **Limitation Act 1953** (Peninsular Malaysia):
  - claims in **contract**: **6 years from accrual** (s6(1)(a));
  - judgment enforcement: **12 years** (s6(3));
  - a written acknowledgment or part payment restarts the period (s26(2), per a 2026 case report).

  Sabah and Sarawak have their own Limitation Ordinances: **UNVERIFIED** periods. Sources: hba.org.my copy of the Act; UK P&I (2017); Chambers Litigation 2025.
- **Any Chaser message to an external party is Amber under the existing policy.** Keep it that way.

---

## 10. PDPA 2010 and the 2024 amendments

Sources:
- Mayer Brown, 25 Jul 2025
- DLA Piper Privacy Matters, Mar 2025
- CMS, 2025
- Commissioner's guidelines: DPO and Data Breach Notification (**25 Feb 2025**); Cross-Border Personal Data Transfer, CBPDT (**29 Apr 2025**)

Primary guideline PDFs on pdp.gov.my were not opened (**UNVERIFIED** at primary level).

- **Commencement:** amendments took effect on 1 Jan 2025, 1 Apr 2025 (cross-border transfer, processor duties, penalties, biometric data) and **1 Jun 2025** (DPO, breach notification, portability).
- **Cross-border transfer (new s129)** applies to hosting in **AWS ap-southeast-2 (Sydney)** and to OpenAI (US) and Google Drive. The **old Minister's whitelist is gone.** A transfer is allowed if **any one** of these holds:
  1. **Substantially similar law or adequate protection** in the destination. The controller documents this in a **Transfer Impact Assessment (TIA), valid up to 3 years**.
  2. **Consent** from the data subject, with written notice.
  3. The transfer is **necessary for a contract** with the data subject or in their interest.
  4. Legal proceedings or advice.
  5. **Reasonable precautions and due diligence**: binding corporate rules, **contractual clauses** (ASEAN Model Contractual Clauses, EU SCCs) or certifications (APEC CBPR/PRP).

  **Sydney hosting is therefore permitted**, provided a documented basis exists. Australia's Privacy Act 1988 is a plausible "substantially similar law" case; this is a self-assessment, **UNVERIFIED** as accepted. In practice, use (1) plus (5): a TIA plus an AWS DPA with SCC-style clauses. Do the same for OpenAI and Google.
- **Roles:**
  - For tenant data (vendors, customers, staff), **the SME tenant is the data controller** and **SusunAI is the data processor**.
  - Processors are now **directly bound by the Security Principle (s9)**.
  - SusunAI is the **controller** for its own user accounts.
- **Breach notification** (DBN Guideline, per DLA Piper):
  - notify the **Commissioner within 72 hours** of becoming aware;
  - if notifying late, give written reasons;
  - notify **affected data subjects within 7 days of the Commissioner notification** where there is "significant harm" (financial loss, sensitive data, identity-fraud risk);
  - also notify the Commissioner if more than **1,000** data subjects are affected;
  - keep a **breach register for at least 2 years**.

  SusunAI as processor must notify the tenant (controller) promptly. Set this in the DPA, for example within 24 hours.
- **DPO** (s12; DPO Guideline):
  - both controllers and processors must appoint one when processing personal data of **>20,000 data subjects**, **sensitive personal data (including financial information) of >10,000**, or doing **regular and systematic monitoring**;
  - the DPO must be proficient in **BM and English** and resident in Malaysia or easily contactable;
  - register the DPO with the Commissioner **within 21 days** of appointment.

  A finance back-office holding bank statements and payroll may cross the 10,000 sensitive-data threshold as tenants grow.
- **Data portability (s43A):** the data subject may ask for direct transmission to another controller, where technically feasible. Build an export.
- **Retention Principle (s10):** do not keep personal data longer than the purpose needs. This is reconciled with tax and SST law, which require **7 years**. Policy: retain finance records 7 years after the end of the relevant YA or taxable period, then delete or anonymise. Immutable audit logs must therefore support **crypto-shredding or redaction of personal fields** after retention ends.
- **Penalties:** up to **RM1,000,000** and/or **3 years' imprisonment** for breaching the principles.
- **Data residency is a separate issue from PDPA.**
  - **SST records must be kept in Malaysia unless the Customs DG permits otherwise** (MySST FAQ).
  - Companies Act s245 and ITA rules require records to be **producible in Malaysia**.

  An S3 vault in Sydney does **not** obviously satisfy the SST "kept in Malaysia" wording. See Open Questions.

---

## 11. Calendar: holidays and weekends

- **Weekends differ by state:**
  - **Kedah, Kelantan, Terengganu: Friday–Saturday** (working week Sunday–Thursday);
  - **Johor: Saturday–Sunday since 1 Jan 2025**. It had been Friday–Saturday from 2014 to 2024 (The Star and Malay Mail, 7 Oct 2024);
  - all other states and federal territories: Saturday–Sunday.

  No 2026 change was found (**UNVERIFIED** after early 2026).
- **Public holidays:**
  - **Federal** holidays are gazetted by the Prime Minister's Department (BKPP). **State** holidays are set by each state, for example Sultan's birthdays, Thaipusam in some states, Nuzul Al-Quran, Sarawak Day 22 Jul, Sabah Christmas Eve, and Federal Territory Day 1 Feb (FTs only).
  - The **2027 list was issued around 27 Aug 2026** (FMM circular GI/15/2026). It has about 15 national holidays.
  - Islamic holiday dates **depend on moon sighting** and can move by a day.
  - When a holiday falls on a weekly rest day, the **next working day** is usually a replacement holiday. The details vary by state: **UNVERIFIED**.
  - Calendar is **per state**, keyed by the tenant's state code and, for contacts, the recipient's state.
- **Scheduling rules:**
  - statutory due dates (EPF, SOCSO, PCB on the 15th; SST-02 at month end) are **calendar dates**;
  - for EPF, KWSP accepts payment on the next working day without a charge when the 15th is a weekend or holiday;
  - for other schemes, **pay on the last working day before** (conservative) unless confirmed;
  - customer reminders go only on the **recipient state's working days**, during business hours (09:00–18:00 MYT, UTC+8, no DST);
  - avoid sending on major festival days (Hari Raya, CNY, Deepavali, Christmas) even if the tenant's state has no holiday.

---

## Machine-checkable rules

`Agent`: COL = Collector, AUD = Auditor, CHS = Chaser, CMP = Compliance Guardian, TRS = Treasury. "Severity" suggests the policy lane: G (Green), A (Amber), R (Red).

| ID | Rule | Agent | Check type | Value / regex | Sev | Source |
|---|---|---|---|---|---|---|
| MY-EINV-1 | Tenant is e-invoice-exempt if annual revenue < RM3,000,000 **and** no group or related entity has revenue ≥ RM3m | CMP | threshold | `revenue < 3_000_000 AND NOT group_ge_3m` | A (needs human confirmation) | Guideline v4.8 §1.6.1(e), §1.6.10 |
| MY-EINV-2 | Implementation date for a tenant crossing RM3m in YA ≥ 2026 = 1 Jan of YA+2 | CMP/TRS | deadline | `date(ya+2,1,1)` | A | FAQ Q12–Q13 (4 Sep 2026) |
| MY-EINV-3 | Phase 4 relaxation ends 2027-12-31. After that, per-transaction rules and penalties apply | CMP | deadline | `2027-12-31` | A | Specific Guideline v4.9 Table 16.1 |
| MY-EINV-4 | Consolidated e-invoice for month M must be submitted by M_end + 7 calendar days | CMP/CHS | deadline | `month_end + 7d` | A | Specific Guideline §3.6.2 |
| MY-EINV-5 | After relaxation, no consolidation for a single transaction > RM10,000 | CMP | threshold | `amount > 10_000 → individual e-invoice` | A | Specific Guideline §3.7.2 item 7 |
| MY-EINV-6 | Buyer rejection or supplier cancellation only within 72h of validation | CMP/AUD | deadline | `now - validated_at <= 72h` | R if exceeded (use a credit or debit note instead) | Guideline v4.8 §2.3.6 |
| MY-EINV-7 | Required fields present (see §1.3): supplier/buyer name, TIN, reg ID + scheme, address, contact; supplier MSIC + activity description; invoice no., date/time, type, currency; per line classification, description, unit price, tax type, tax amount, subtotal; totals excl./incl. tax, payable | CMP | required field | list | A | Guideline v4.8 App. 1 |
| MY-EINV-8 | Supplier SST number required if supplier is SST-registered, else `NA` | CMP | required field | `^(NA\|[A-Z0-9-]{1,35}(;[A-Z0-9-]{1,35})?)$`, len ≤ 35 | A | SDK invoice v1.1 |
| MY-EINV-9 | Generic TIN must match its context (010 consolidated buyer or MyKad-only individual; 020 foreign buyer; 030 foreign supplier in self-billed; 040 government) | CMP | regex + context | `^EI00000000(010\|020\|030\|040)$` | A | Specific Guideline App. 1 |
| MY-EINV-10 | Credit, debit and refund notes must reference the original IRBM UID | CMP | required field | `type in {02,03,04,12,13,14} → original_uid != null` | A | Guideline App. 1 #21 |
| MY-EINV-11 | Purchases from foreign suppliers (incl. SaaS) need a self-billed e-invoice if tenant is in scope | CMP | rule | `supplier_country != MYS AND tenant_in_scope → type 11, class 034/035` | A | Specific Guideline §8.3(b) |
| MY-EINV-12 | Code-table validation | CMP | regex | type `^(0[1-4]\|1[1-4])$`; tax `^(0[1-6]\|E)$`; class `^\d{3}$` in table; MSIC `^\d{5}$`; state `^(0[1-9]\|1[0-7])$`; country `^[A-Z]{3}$` | A | SDK code tables |
| MY-EINV-13 | Contact number in E.164 | CMP | regex | `^\+\d{7,15}$` (MY: `^\+60(1\d{8,9}\|[3-9]\d{7,8})$`) | G (auto-normalise) | SDK invoice v1.1 |
| MY-EINV-14 | Missing e-invoice is **not** a block on tax deduction; treat as a data-quality flag only | CMP | rule | never Red on deductibility for this reason | G/A | FAQ Q4 |
| MY-EINV-15 | Staff claims may use e-invoice in employee's name or ordinary receipt | CHS/CMP | rule | accept `buyer = employee` when claim is linked to an employee | G | Specific Guideline §7.4 |
| MY-EINV-16 | MyInvois API rate limits | CMP | threshold | login ≤12 RPM; submit ≤100 RPM; ≤100 docs and ≤5MB per submission; ≤300KB per doc | (system) | SDK integration practices; Specific Guideline §3.6.4 |
| MY-SST-1 | Service tax rate 8% standard; 6% for F&B, telecom, parking, logistics, construction, private healthcare, education, rental/leasing (from 2026-01-01) | CMP/AUD | rate | `{standard:0.08, reduced:0.06}` with category map, dated | A on mismatch | MySST Background (19 Jul 2026) |
| MY-SST-2 | Sales tax rates | CMP | rate | `{0, 0.05, 0.10}` + specific | A | MOF Jun 2025 |
| MY-SST-3 | Credit or charge card service tax | AUD | rate | RM25 per card per year | G | MySST Background |
| MY-SST-4 | Tax on an invoice must equal base × rate (within rounding) | AUD | rate | `abs(tax - round(base*rate,2)) <= 0.01` per rate band | A | Derived |
| MY-SST-5 | SST-02 due on the last day of the month after each 2-month period; file a nil return too | TRS/CMP | deadline | `eomonth(period_end + 1 month)` | A | MySST FAQ |
| MY-SST-6 | Late SST penalty schedule | TRS | rate | 10% (days 1–30), +15% (31–60), +15% (61–90), max 40% | — | MySST FAQ |
| MY-SST-7 | Registration threshold watch: sales tax (manufacturer) RM500k; service tax generally RM500k; construction, private healthcare and (per one source) F&B RM1.5m | CMP/TRS | threshold | rolling 12-month taxable value | A (advise registration) | MySST Background; MOF Jun 2025; partly UNVERIFIED |
| MY-SST-8 | SST invoice should show supplier SST number, tax rate and tax amount per rate; in BM or English | CMP | required field | list | A | MySST FAQ; reg. particulars UNVERIFIED |
| MY-SST-9 | SST number format hint | COL/CMP | regex | `^[A-Z]\d{2}-\d{4}-\d{8}$` (soft; flag, do not block) | G | UNVERIFIED pattern |
| MY-SST-10 | Service charge (e.g. 10%) is not tax | COL/AUD | rule | separate `service_charge` from `tax` | G | Practice |
| MY-TAX-1 | Entertainment expense deductible at 50% unless a proviso category applies (staff, logo promo items, product launch, business of entertainment, public events) | CMP | rate | `deductible_pct ∈ {0.5, 1.0}`; default 0.5 if client entertainment | A | PR 4/2015; ITA s39(1)(l) |
| MY-TAX-2 | Fines, penalties, compounds, late-payment penalties to government are non-deductible | CMP | rule | category → 0% | G | ITA s39 (UNVERIFIED detail) |
| MY-TAX-3 | Asset ≤ RM2,000 each qualifies as small value asset (100% CA); non-MSMC cap RM20,000 per YA | CMP | threshold | `cost <= 2000`; `sum <= 20000 unless MSMC` | A | PR 4/2026 (30 Sep 2026) |
| MY-TAX-4 | Purchase > RM2,000 of durable item is a possible capital item | AUD | threshold | `amount > 2000 AND category in capex_like` | A | Derived from PR 4/2026 |
| MY-TAX-5 | Form C due 7 months after FYE | TRS/CMP | deadline | `fye + 7 months` | A | Secondary 2026 sources |
| MY-REC-1 | Retain source documents and ledger ≥ 7 years after end of YA/period; originals kept even if digitised | (platform) | retention | `retain_until = period_end + 7y` (S3 Object Lock ≥ this) | — | PR 4/2000; Companies Act s245; MySST FAQ |
| MY-REC-2 | Records language BM or English | COL | rule | translate Manglish or other-language notes into an English ledger memo; keep original | G | MySST FAQ |
| MY-PAY-1 | EPF employee 11%, employer 13% (wages ≤ RM5,000) / 12% (> RM5,000), Malaysian < 60 | TRS | rate | band tables, dated | A | KWSP; Third Schedule (1 Oct 2025) |
| MY-PAY-2 | EPF non-Malaysian 2% + 2% (from 2025-10-01) | TRS | rate | 0.02 / 0.02 | A | Crowe 2025; MoF Oct 2026 |
| MY-PAY-3 | SOCSO Cat.1 1.75% employer + 0.5% employee; EIS 0.2% + 0.2%; SKBBK 0.75% employee (from 2026-06-01); ceiling RM6,000 | TRS | rate | dated table | A | PERKESO |
| MY-PAY-4 | HRD Corp 1% if ≥10 Malaysian employees; 0.5% optional 5–9 | TRS | rate/threshold | headcount bands | A | hrdcorp.gov.my |
| MY-PAY-5 | EPF, SOCSO, EIS, SKBBK and PCB due by the 15th of the following month | TRS/CHS | deadline | `date(next_month,15)`; EPF: next working day OK if the 15th is not a working day | A | KWSP; PERKESO; hasil.gov.my |
| MY-PAY-6 | SOCSO late interest 6% a year, daily, minimum RM5 | TRS | rate | 0.06/365 per day | — | PERKESO |
| MY-PAYM-1 | Cash rounding: total rounds to nearest RM0.05 (1,2,6,7 down; 3,4,8,9 up). Allow ±RM0.02 when matching receipt total to payment | AUD | rate | `round(total*20)/20` | G | BNM 2008 |
| MY-PAYM-2 | DuitNow recipient reference ≤ 140 chars; end-to-end ID ≤ 35 chars; use both as matching keys | COL/AUD | regex | `^.{0,140}$`, `^.{0,35}$` | G | HSBC MY 2021; Bank Islam spec |
| MY-FMT-1 | New BRN | COL/CMP | regex | `^(19\|20)\d{2}(0[1-6])\d{6}$` | A on fail | SSM 2019 |
| MY-FMT-2 | Old company number | COL | regex | `^\d{1,7}-[A-Z]$` → map to new BRN before MyInvois | A | SSM / dnh.com.my |
| MY-FMT-3 | NRIC | COL/CMP | regex | `^\d{2}(0[1-9]\|1[0-2])(0[1-9]\|[12]\d\|3[01])-?\d{2}-?\d{4}$` | A | UNVERIFIED (JPN) |
| MY-FMT-4 | Individual TIN | COL/CMP | regex | `^IG\d{9,11}$`, then API validation | A | FAQ Q32; length UNVERIFIED |
| MY-FMT-5 | Non-individual TIN (loose) | COL/CMP | regex | `^[A-Z]{1,2}\d{8,12}$`, len ≤ 14, then API validation | A | UNVERIFIED |
| MY-FMT-6 | MSIC | CMP | regex | `^\d{5}$` | A | SDK |
| MY-FMT-7 | Postcode | COL | regex | `^\d{5}$`; cross-check state code (soft) | G | Practice |
| MY-FMT-8 | Malaysian phone | COL/CHS | regex | normalise to `^\+60(1\d{8,9}\|[3-9]\d{7,8})$` | G | E.164 |
| MY-FMT-9 | Dates on MY documents are day-first | COL | rule | parse `DD/MM/YYYY`, `DD-MM-YY`, `D MMM YYYY` incl. BM months (Mac, Mei, Ogos, Okt, Dis); never MM/DD | A on ambiguity | Practice |
| MY-FMT-10 | Currency MYR; amount regex | COL | regex | `^(RM\|MYR)\s?-?\d{1,3}(,\d{3})*(\.\d{2})?$` | G | Practice |
| MY-CAL-1 | Weekend by state: Kedah, Kelantan, Terengganu Fri–Sat; all others (incl. Johor from 2025-01-01) Sat–Sun | CHS/TRS | rule | state code `02, 03, 11` → Fri/Sat | — | The Star, Oct 2024 |
| MY-CAL-2 | External reminders only on recipient state's working days, 09:00–18:00 MYT (UTC+8) | CHS | rule | calendar check | A if outside | Policy |
| MY-CAL-3 | Holidays are per state; Islamic dates are provisional until confirmed | CHS/TRS | rule | `holiday(state, date)` from yearly gazette import | — | BKPP 2027 list |
| MY-COLL-1 | No messages to third parties about a debt; no threats; no public posting | CHS | rule | content and recipient filter | R | Consumer Credit Act 2025 (spirit); Penal Code |
| MY-COLL-2 | Flag receivables older than 6 years from due date as possibly time-barred (Peninsular) | CHS/AUD | deadline | `due_date + 6y` | A | Limitation Act 1953 s6(1)(a) |
| MY-COLL-3 | Late-payment interest only if contract or invoice terms state it | CHS | rule | `terms.late_interest != null` | A | Practice |
| MY-COLL-4 | Construction tenants: payment response due 10 working days after payment claim (CIPAA) | CHS/TRS | deadline | `+10 working days` | A | CIPAA 2012 |
| MY-PDPA-1 | Breach: notify the Commissioner ≤ 72h; data subjects ≤ 7 days after (if significant harm); keep a breach register ≥ 2y | (platform) | deadline | `72h`, `+7d`, `2y` | R | DBN Guideline 25 Feb 2025 |
| MY-PDPA-2 | Cross-border transfer needs a documented s129 basis (TIA ≤ 3y, contract clauses, consent) for each destination (AWS Sydney, OpenAI US, Google) | (platform) | required field | `transfer_register[dest].basis != null AND tia_date > now-3y` | R | CBPDT Guideline 29 Apr 2025 |
| MY-PDPA-3 | Appoint a DPO when >20,000 data subjects, or >10,000 with sensitive (incl. financial) data; notify the Commissioner within 21 days | (platform) | threshold | counts | A | DPO Guideline 25 Feb 2025 |
| MY-PDPA-4 | Support data portability export and post-retention deletion or crypto-shredding of personal fields | (platform) | rule | — | — | PDPA s43A, s10 |

---

## Corrections to idea.md

1. **"RM3M mandatory e-Invoicing exemption threshold (effective Sept 2026)" is correct.**
   - It took effect on **1 Sep 2026** (HASiL media release, 30 Aug 2026; Guideline v4.8).
   - Add three qualifications:
     - the exemption is **lost if a corporate shareholder, holding company or related company has revenue of RM3m or more**;
     - revenue is measured on YA2022 (or the first years of operation);
     - crossing RM3m later triggers the mandate on 1 January of the second following year.
   - "Phase 4 grace periods" is also correct. Name them: Phase 4 relaxation **until 31 Dec 2027**, and SVDP from 7 Jul 2026 to 31 Dec 2027.
2. **"no validated e-Invoice / TIN details, no payment or tax deduction" overstates the law.** LHDN FAQ Q4 (4 Sep 2026) says deductions can still be claimed with existing documentation. Rephrase it as a **buyer or procurement policy**, not a legal rule. Compliance Guardian must never mark an expense non-deductible only because the e-invoice is missing.
3. **"SEA SMEs" / "SEA Tax Readiness" / "Southeast Asian SMEs" is wrong for this product.** The scope is **Malaysia only**. This also applies to `product.md` §1 and pillar 4.
4. **"Month-end … SST summary computed".** SST is filed **every 2 months** (SST-02, due at the end of the month after the period), not monthly. The close pack should show the SST position for the current 2-month period.
5. **"recurring commitments (payroll, rent, EPF/SOCSO)" is incomplete.** Also include EIS, LINDUNG 24 Jam (SKBBK, 0.75% employee from 1 Jun 2026), PCB/MTD, HRD Corp levy, mandatory EPF for foreign workers (2% + 2% since 1 Oct 2025), SST-02, CP204 instalments and Form C. Most are due on the **15th**.
6. **"TIN, BRN, SST reg, classification".** Add **MSIC code** (supplier), **contact number in E.164**, **state code**, and the **IRBM UID + QR validation link**. "Classification" means the 3-digit LHDN classification code (001–045). There is no "entertainment" code; entertainment is a deductibility tag.
7. **Hosting in `ap-southeast-2` (Sydney) is not addressed for Malaysian law.**
   - PDPA s129 allows it only with a documented basis (TIA, contract clauses).
   - **SST records must be kept in Malaysia unless the Customs DG permits otherwise.**
   - OpenAI (US) and Google Drive are further cross-border transfers.

   See Open Questions.
8. **"Immutable End-to-End Audit Log" with no retention or erasure design.** PDPA's Retention Principle and the 7-year legal retention need a defined end of life: Object Lock for 7 years, then deletion, plus redaction or crypto-shredding of personal fields in the hash-chained log.
9. **Missing Malaysian items:**
   - the **72-hour e-invoice rejection/cancellation window**;
   - **consolidated e-invoices** (monthly, within 7 days), which the SME itself may need to issue;
   - **self-billed e-invoices for foreign suppliers** (SaaS, imports) and for payments to individuals not in business;
   - **employee claims may use receipts or e-invoices in the employee's name**, which matters for the Chaser's staff-receipt loop;
   - the **cash rounding to 5 sen** tolerance for matching;
   - **state-specific weekends** (Kedah, Kelantan, Terengganu) for reminder scheduling;
   - **Consumer Credit Act 2025** harassment rules and the **6-year limitation period** for the AR Chaser;
   - **PDPA DPO and 72-hour breach notification** duties;
   - the **MyInvois intermediary model** (`onbehalfof` + permission granted in the taxpayer's portal), if SusunAI will ever submit e-invoices for tenants.
10. **"DuitNow QR / instant transfer screenshots"** is fine. The useful matching keys are the **Recipient Reference (≤140 characters)** and the bank **reference number**, not only amount and date.

---

## Open questions (need a human decision)

> **Decided 2026-11-30 (user):**
> - **Q1/Q2 — Target and e-invoice role:** first target is tenants **below RM3m** (e-invoice exempt). Compliance Guardian is a **buyer-side checker** (validates supplier e-invoices and receipts). Issuing or submitting e-invoices through MyInvois as an intermediary is a later spec.
> - **Q4 — Data residency:** for the hackathon, hosting stays in the project Region `ap-southeast-2` (Sydney). Storage and infrastructure are designed to be Region-agnostic, so a production deployment can run in an AWS project in `ap-southeast-5` (Kuala Lumpur) to meet the SST "records kept in Malaysia" rule. The PDPA s129 transfer basis (MY-PDPA-2) is still needed before real customer data is used.

1. **Target SME size and e-invoice status.** Is the target tenant below RM3m (exempt, receives e-invoices only as a buyer) or RM3m–RM5m (Phase 4, issuing e-invoices; relaxation until 31 Dec 2027)?
   - If exempt, Compliance Guardian is mainly a **buyer-side** checker (validating supplier e-invoices and receipts).
   - If in scope, SusunAI may need to **issue or submit** e-invoices, including consolidated and self-billed ones, which needs an intermediary integration.
2. **Will SusunAI submit to MyInvois on a tenant's behalf (intermediary), or only check and export?** Submitting needs digital certificates, sandbox credentials and the tenant granting permission in the MyInvois portal.
3. **SST-registered tenants only, or all?** SST checks differ for registered suppliers (charge tax, file SST-02) and non-registered businesses (only check supplier invoices).
4. **Data residency.** Do we:
   - (a) stay in ap-southeast-2 with a PDPA TIA and contract clauses, and get advice on the SST "records kept in Malaysia" rule (DG approval, or a copy held in Malaysia by the tenant, such as their own Google Drive or local storage); or
   - (b) move to an AWS Malaysia Region (`ap-southeast-5`, Kuala Lumpur)?

   Per CLAUDE.md, the project's selected Region is fixed. Confirm it in AWS Settings > View all projects > Overview > Additional Info > Region before choosing (b).
5. **Data processing agreement (DPA) and DPO.** Who signs the controller/processor DPA with tenants? Do we appoint a DPO now or at the thresholds (20,000 / 10,000 sensitive)?
6. **Retention period.** Confirm **7 years** from the end of the YA or taxable period for documents and ledger, and what happens to audit-log personal data after that.
7. **Bank coverage.** Which banks go first? We need real anonymised CSV and PDF samples. No published formats were found.
8. **Accounting exports.** Which of Bukku, AutoCount, SQL Accounting and Xero come first? Each needs its real templates downloaded from the product, because the columns are not published.
9. **Collections tone and limits.** Should the Chaser ever send a creditor-issued "notice of demand", or stop at reminders and hand over to a lawyer? Should it add contractual late-payment interest?
10. **Payroll scope.** Will Treasury only **forecast** statutory outflows, or also **calculate** them? Calculation needs official band tables (EPF Third Schedule, PERKESO tables, PCB formula), which this pass did not import.
11. **Re-verification owner and cadence.** Who re-checks this file? Suggested triggers: each Budget (October), each e-invoice guideline update, 1 January and 1 July.

---

## UNVERIFIED register (summary)

- Individual and non-individual TIN digit lengths; the UID and QR link format.
- FAQ Q15–Q19 wording on stopping voluntary e-invoicing (read via a secondary summary).
- The general service tax threshold of RM500k and the F&B RM1.5m threshold on an official page; rental and leasing at 6% formally gazetted; SST number format; Service Tax Regulations 2018 invoice particulars; imported-services SST-02A mechanics; Budget 2027 elderly-care 6% enacted.
- Entertainment gift sub-rules; the full s39 non-deductible list; general capital allowance rates; CP204 instalment day; conditions for keeping records offshore under Companies Act s245(5).
- EPF rates for 60+ and special categories; SOCSO Category 2; a separate EIS due date; whether SKBBK became voluntary after Jul 2026; HRD Corp levy due day; foreign worker levy.
- JomPAY and FPX field lengths and limits; **all bank CSV formats**; Xero, Bukku, AutoCount and SQL column layouts.
- NRIC place-of-birth codes; postcode-to-state ranges; phone number lengths.
- Penal Code section numbers; Consumer Credit Act commencement and scope for B2B; judgment interest rate; LOD norms; Sabah and Sarawak limitation periods.
- PDPA primary guideline texts on pdp.gov.my (figures taken from law-firm summaries); Australia as "substantially similar law".
- Replacement-holiday rules per state; any 2026 weekend changes.

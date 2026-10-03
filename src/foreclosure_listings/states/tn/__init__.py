"""Tennessee source pack: nine foreclosure sale publishers.

Every source is registered here, including the one that cannot be built yet.
A source that is off carries the reason why, and the runner prints it in every
summary, so an outstanding gap cannot be quietly forgotten.

Three of the nine (Brock & Scott, ServiceLink, LOGS Legal) are the same firms
Alabama pulls from; their logic lives once in ``foreclosure_listings.firms``
and is bound to Tennessee here.

Tennessee foreclosure is non-judicial, so the publishers are mostly trustees
and their posting services rather than courts. Two of them (Better Choice
Notices and RAS's own posting) overlap heavily with the firm sources: Better
Choice is a posting platform that names the law firm on every notice, and five
firms account for 98% of its Tennessee volume. The cross-source merge is what
collapses those, so the overlap costs nothing downstream.

Row-count floors are **provisional**. Each is set well under a single
observation taken 2026-10-03 and exists only to catch a collapse; the runner
also compares against the trailing median of recent runs, which is what
catches slow decay. Tighten these after three clean runs and update the note
with the date.
"""

from foreclosure_listings.models import SourceSpec

STATE = "TN"

SOURCES = [
    SourceSpec(
        key="ras_crane",
        name="Robertson, Anschutz, Schneid, Crane & Partners (RAS)",
        state=STATE,
        common_url="https://rascranesalesinfo.com/TN-Sales",
        transport="http",
        # The firm's own table: file number, county and a full address with ZIP.
        trust=80,
        expected_min_rows=25,
        expected_max_rows=2000,
        notes="ASP.NET WebForms + a Telerik RadGrid, behind a disclaimer page "
              "that is accepted with one postback. 84 rows verified 2026-10-03. "
              "The server negotiates ONLY static-RSA TLS 1.2 cipher suites, which "
              "Python's default SSL context does not offer, so a plain requests "
              "call is reset at the handshake while curl succeeds; the adapter "
              "mounts a host-scoped SSL context that adds them back. The grid "
              "pages 15 at a time; a RadGrid PageSize command returns every row "
              "in one response, asserted against the grid's own 'of N' count.",
    ),
    SourceSpec(
        key="servicelink",
        name="ServiceLink Auction",
        state=STATE,
        common_url="https://www.servicelinkauction.com/tennessee",
        transport="http",
        trust=85,
        expected_min_rows=40,
        expected_max_rows=1000,
        supports_server_date_filter=True,
        notes="Same JSON API as Alabama (firms/servicelink.py). 128 rows "
              "verified 2026-10-03 -- over the 100-row cap, so Tennessee is the "
              "first state where the date-window partition actually runs.",
    ),
    SourceSpec(
        key="nw_posting",
        name="Nationwide Posting Services",
        state=STATE,
        common_url="https://nwpostingservices.com/",
        transport="http",
        # Street, city, county, state and ZIP as separate fields.
        trust=78,
        expected_min_rows=35,
        expected_max_rows=3000,
        notes="The page's DataTable is filled by POST /Public/getAuctions, which "
              "returns plain JSON for the form fields State/County/ZipCode/"
              "SaleDateFrom/SaleDateTo. 120 TN rows verified 2026-10-03, one "
              "response, no pagination. A postponed sale carries its new date "
              "inside a <span class='postponed'> in NewSaledate. Each row links "
              "to its own notice document, used as the per-listing URL.",
    ),
    SourceSpec(
        key="logs_legal",
        name="LOGS Legal Group LLP",
        state=STATE,
        common_url="https://www.logs.com/tn-sales-report.html",
        transport="http",
        trust=70,
        expected_min_rows=40,
        expected_max_rows=3000,
        notes="Same public Power BI design as Alabama (firms/logs_legal.py), its "
              "own report and entity 'web Upcoming Sales Report TN'. 138 rows "
              "verified 2026-10-03. logs.com answers plain clients with a "
              "Cloudflare challenge, so the key is read from "
              "_state/powerbi_embeds.json; it was seeded by a headed-browser "
              "visit and `run.py --state TN --refresh-powerbi` re-reads it.",
    ),
    SourceSpec(
        key="brock_scott",
        name="Brock & Scott, PLLC",
        state=STATE,
        common_url="https://www.brockandscott.com/foreclosure-sales/?_sft_foreclosure_state=tn",
        transport="http",
        trust=78,
        expected_min_rows=10,
        expected_max_rows=2000,
        supports_server_date_filter=True,
        notes="Same site as Alabama (firms/brock_scott.py). 36 TN rows verified "
              "2026-10-03 ('Showing 20 of 36').",
    ),
    SourceSpec(
        key="internet_postings",
        name="Internet Postings (Attorney's Title Group)",
        state=STATE,
        common_url="https://internetpostings.com/",
        transport="http",
        trust=78,
        expected_min_rows=60,
        expected_max_rows=3000,
        notes="ASP.NET WebForms. The listings sit behind a Terms of Service "
              "checkbox (a bidding disclaimer; it says nothing about automated "
              "access), accepted with two postbacks. The grid then shows AR and "
              "TN together (458 rows); a State postback plus Search narrows it "
              "server-side to 200 TN rows, verified 2026-10-03, no pagination.",
    ),
    SourceSpec(
        key="better_choice",
        name="Better Choice Notices",
        state=STATE,
        common_url="https://www.betterchoicenotices.com/",
        transport="http",
        # A posting platform, not a firm: free-text addresses, a third of them
        # with no city or ZIP. It never wins a merge against a firm's own row.
        trust=45,
        expected_min_rows=120,
        expected_max_rows=5000,
        notes="React app over a public JSON API at api.betterchoicenotices.com. "
              "/api/notices/?stateId=44 with searchFromDate=today returns every "
              "notice still running (403 on 2026-10-03; each row repeats the "
              "total as row_count, which the fetch asserts against). The largest "
              "TN source and mostly an aggregator: Rubin Lublin, RAS, LOGS, "
              "Aldridge Pite and Brock & Scott are 98% of it. A postponement is a "
              "NEW notice sharing the original's bcns_id, so the newest per "
              "bcns_id wins. A few portfolio notices list several houses in one "
              "address field; each house becomes its own row. 153 of 403 carry "
              "no ZIP, so this source leans on Smarty more than any other.",
    ),
    SourceSpec(
        key="anchor_posting",
        name="Anchor Posting",
        state=STATE,
        common_url="https://anchorposting.com/tn-foreclosure-search/",
        transport="http",
        trust=74,
        expected_min_rows=8,
        expected_max_rows=2000,
        notes="WordPress + wpDataTables with serverSide=false, so every row is in "
              "the HTML. 26 rows verified 2026-10-03. The address cell puts TWO "
              "spaces before the ZIP, which the address splitter would read as a "
              "line break, so it is whitespace-collapsed first.",
    ),
    SourceSpec(
        key="altisource",
        name="Altisource Trustee Services",
        state=STATE,
        common_url="https://www.altisource.com/TrusteeSearchV2.aspx",
        transport="http",
        trust=60,
        expected_min_rows=0,
        expected_max_rows=5000,
        enabled=False,
        blocked_reason=("the trustee search requires a registered Altisource "
                        "account and a captcha on every login; needs an account "
                        "decision before it can be built"),
        notes="Investigated 2026-10-03. TrusteeSearchV2.aspx answers 302 to "
              "/LoginPage.aspx for an anonymous session. Registration is free "
              "(name, company, email, phone, password) but it is an account in "
              "someone's name, so it is not created on anyone's behalf. Covers "
              "Western Progressive / Power Default sales in TN.",
    ),
]

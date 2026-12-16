"""Product catalogue (seed data) and product-family metadata.

The catalogue is written into the `products` table when the synthetic bank is
generated, so tools read it from the database like any other reference data.
Benefit/campaign strings are *facts*: the message generator may only repeat
claims that appear here, and the compliance gate verifies that.
"""
from __future__ import annotations

FAMILIES = ("personal_loan", "credit_card", "fixed_deposit")

FAMILY_LABEL = {
    "personal_loan": "Personal Loan",
    "credit_card": "Credit Card",
    "fixed_deposit": "Fixed Deposit",
}

# Rough annual revenue contribution used only to turn "probability" into
# "expected value" for ranking. Documented trade-off: real banks would use
# product P&L from finance.
ANNUAL_REVENUE_RATE = {"personal_loan": 0.04}      # % of sanctioned amount (margin + fee)
ANNUAL_REVENUE_RATE_LAF = 0.02                     # secured lending earns a thinner margin
ANNUAL_REVENUE_FLAT = {"credit_card": 8000.0}      # rupees per active card per year
ANNUAL_REVENUE_RATE_FD = 0.012                     # spread earned on deposited amount

PRODUCT_SEED = [
    dict(product_id="PL_INSTANT", family="personal_loan", variant="pl_instant",
         name="Aurora Instant Personal Loan", min_amount=50_000, max_amount=4_000_000,
         rate_min=10.49, rate_max=15.99, tenure_min=12, tenure_max=60, fee_pct=1.0,
         benefits_en=["Instant digital disbursal", "Minimal paperwork for existing customers",
                      "Flexible tenure of 12 to 60 months"],
         benefits_hi=["तुरंत डिजिटल डिस्बर्समेंट", "मौजूदा ग्राहकों के लिए न्यूनतम दस्तावेज़",
                      "12 से 60 महीनों की लचीली अवधि"],
         campaign_en="Processing fee 50% off till month-end",
         campaign_hi="महीने के अंत तक प्रोसेसिंग फीस पर 50% की छूट"),
    dict(product_id="PL_STD", family="personal_loan", variant="pl_std",
         name="Aurora Personal Loan", min_amount=50_000, max_amount=4_000_000,
         rate_min=10.99, rate_max=16.99, tenure_min=12, tenure_max=60, fee_pct=1.5,
         benefits_en=["Flexible tenure of 12 to 60 months", "Simple online application"],
         benefits_hi=["12 से 60 महीनों की लचीली अवधि", "आसान ऑनलाइन आवेदन"],
         campaign_en="Processing fee 50% off till month-end",
         campaign_hi="महीने के अंत तक प्रोसेसिंग फीस पर 50% की छूट"),
    dict(product_id="PL_TOPUP", family="personal_loan", variant="pl_topup",
         name="Aurora Top-up Loan", min_amount=50_000, max_amount=2_500_000,
         rate_min=10.99, rate_max=15.99, tenure_min=12, tenure_max=60, fee_pct=1.0,
         benefits_en=["Top-up on your existing loan with us", "No fresh documentation needed"],
         benefits_hi=["हमारे साथ आपके मौजूदा लोन पर टॉप-अप", "नए दस्तावेज़ों की ज़रूरत नहीं"],
         campaign_en="Processing fee 50% off till month-end",
         campaign_hi="महीने के अंत तक प्रोसेसिंग फीस पर 50% की छूट"),
    dict(product_id="PL_BT", family="personal_loan", variant="pl_bt",
         name="Aurora Loan Transfer + Top-up", min_amount=100_000, max_amount=4_000_000,
         rate_min=10.99, rate_max=15.99, tenure_min=12, tenure_max=60, fee_pct=1.0,
         benefits_en=["Move your higher-rate loan to us", "Add a top-up in the same step"],
         benefits_hi=["अपना ऊँची दर वाला लोन हमारे पास ट्रांसफर करें", "उसी प्रक्रिया में टॉप-अप भी जोड़ें"],
         campaign_en="Processing fee 50% off till month-end",
         campaign_hi="महीने के अंत तक प्रोसेसिंग फीस पर 50% की छूट"),
    dict(product_id="LAF", family="personal_loan", variant="laf",
         name="Aurora Loan Against FD", min_amount=25_000, max_amount=5_000_000,
         rate_min=8.5, rate_max=9.5, tenure_min=6, tenure_max=60, fee_pct=0.5,
         benefits_en=["Borrow without breaking your FD", "Your FD keeps earning interest"],
         benefits_hi=["FD तोड़े बिना लोन लें", "आपकी FD पर ब्याज मिलता रहेगा"],
         campaign_en="", campaign_hi=""),
    dict(product_id="CC_VOYAGER", family="credit_card", variant="cc_travel",
         name="Aurora Voyager Credit Card", min_amount=0, max_amount=0,
         rate_min=0, rate_max=0, tenure_min=0, tenure_max=0, fee_pct=0,
         benefits_en=["Reward points on travel and dining", "Complimentary airport lounge access",
                      "First-year fee waived"],
         benefits_hi=["यात्रा और डाइनिंग पर रिवॉर्ड पॉइंट्स", "एयरपोर्ट लाउंज की सुविधा",
                      "पहले साल की फीस माफ़"],
         campaign_en="", campaign_hi=""),
    dict(product_id="CC_EVERYDAY", family="credit_card", variant="cc_cashback",
         name="Aurora Everyday Cashback Card", min_amount=0, max_amount=0,
         rate_min=0, rate_max=0, tenure_min=0, tenure_max=0, fee_pct=0,
         benefits_en=["Cashback on everyday spends", "First-year fee waived"],
         benefits_hi=["रोज़मर्रा के खर्चों पर कैशबैक", "पहले साल की फीस माफ़"],
         campaign_en="", campaign_hi=""),
    dict(product_id="FD_SMART", family="fixed_deposit", variant="fd_smart",
         name="Aurora Smart Fixed Deposit", min_amount=10_000, max_amount=100_000_000,
         rate_min=6.5, rate_max=7.25, tenure_min=6, tenure_max=120, fee_pct=0,
         benefits_en=["Fixed returns with the tenure of your choice", "Extra interest for senior citizens"],
         benefits_hi=["अपनी पसंद की अवधि के साथ निश्चित रिटर्न", "वरिष्ठ नागरिकों के लिए अतिरिक्त ब्याज"],
         campaign_en="", campaign_hi=""),
    dict(product_id="INS_SHIELD", family="attach_on", variant="credit_shield",
         name="Aurora Credit Shield", min_amount=0, max_amount=0,
         rate_min=0, rate_max=0, tenure_min=0, tenure_max=0, fee_pct=0,
         benefits_en=["Protects your family from loan liability"],
         benefits_hi=["लोन की देनदारी से परिवार की सुरक्षा"],
         campaign_en="", campaign_hi=""),
]

"""A small retrieval model for concrete, single-variable treatment choices.

The left side describes a marketing intent. The right side is a production
instruction. Neither contains an allocation, a case identifier or a score.
"""

import re

from policy import Ranker

LIBRARY = [
    (
        "passing test result demo preview submitted review agent change starter tests",
        "Replace the first sentence with “Run the starter tests before submitting your change for review.”",
    ),
    (
        "first flavor shot isolated bar creme",
        "Replace the first second with the current flavor wrapper alone. Keep the remaining footage and duration unchanged.",
    ),
    (
        "workflow check appear assigned project publication working url verification",
        "Lead with “Check the starter workflow on your published URL.”",
    ),
    (
        "explaining first session verified opens app",
        "Lead with “Open the app for a walkthrough of your first session.”",
    ),
    (
        "draft publish step sandbox campaign",
        "Lead with “Take your draft through its first sandbox publication.”",
    ),
    (
        "result verification practice runs assigned workflow after install",
        "Lead with “Run the assigned workflow and compare the output with the expected result.”",
    ),
    (
        "moving first order cue earlier installs",
        "Lead with “Place your first order in the app.” Keep the remaining message unchanged.",
    ),
    (
        "finance specific examples right guide",
        "Add “For finance teams managing APIs” to the first line of the financial-services guide ad.",
    ),
    (
        "ZIP availability basket",
        "Move the ZIP availability check ahead of the basket example.",
    ),
    (
        "explicit model check low quality starts estimate",
        "Open with “Check your device model and condition before requesting an estimate.”",
    ),
    (
        "first shot ear fit use case",
        "Replace the first second with a side view of the clip seated on the ear during the same activity.",
    ),
    (
        "sizing guide audience explicitly unique confirmed ai factory guide download infrastructure",
        "Lead with “Planning capacity for an AI factory? Start with this infrastructure guide.”",
    ),
    (
        "correct parlour name location",
        "Lead with the confirmed local parlour name and keep the existing visit invitation.",
    ),
    ("PIN code eligibility", "Open with “Check whether we deliver to your PIN code.”"),
    (
        "test mode first payment interaction assigned checkout",
        "Lead the caption with “Use test mode before opening your Payment Link.”",
    ),
    (
        "retailer availability festive montage",
        "Add “Check availability at participating retailers” as an overlay during the first second of the same festive sequence.",
    ),
    (
        "show exact workflow earlier qualified switchers",
        "Replace the first second with a new Fold8 screen recording showing the group chat after switching. Keep the same runtime and the 12.5s messaging title.",
    ),
    (
        "holiday pickup availability",
        "Lead with “Check holiday pickup availability at your store.”",
    ),
    (
        "actual sku availability collection message",
        "Lead the caption with “Check availability for this Coastal Collection model.”",
    ),
    (
        "preview publishing statuses two channel publication cross post",
        "Replace the first instruction with “Check the preview and confirm both channels are live.”",
    ),
    (
        "delivery promise late gift shoppers",
        "Add “Check delivery dates before ordering” to the opening line.",
    ),
    (
        "attended qualified token spend demo",
        "Open with “Bring a finance owner and two connected AI providers to the demo.”",
    ),
    (
        "four distinct lines active ports complete",
        "Lead with “Ready to bring four phones and complete the required transfers?”",
    ),
    (
        "attended eligible kangoo electric test drive",
        "Open with “Choose a dealer appointment for a Kangoo E-Tech Electric drive.”",
    ),
    (
        "fulfilled paid featured tiramisu drink order",
        "Lead with “Choose your tiramisu tea and a pickup time.”",
    ),
    (
        "confirmed eligible gift claim",
        "Lead with “Find a participating Secret Santa poster to start your claim.”",
    ),
]
VISUAL = [
    (
        "coffee time pickup selector phone",
        "Enlarge only the existing order-ahead lettering within the same cut.",
    ),
    (
        "screen labeled Quick Share",
        "Increase only the Quick Share label contrast on the same frames.",
    ),
    (
        "Samsung presents cast",
        "Increase only the introduction title weight over the same cast shot.",
    ),
    (
        "Same phones New plan",
        "Increase only the size of “Same phones” without adding a price.",
    ),
    (
        "month per line for 4 lines",
        "Increase only the type size of the four-line qualifier.",
    ),
    ("group chat messages", "Increase only the size of the group-chat question."),
    (
        "populated weekly shift schedule",
        "Emphasize only the “This Week” heading with a heavier weight.",
    ),
    (
        "training runner profile blue ear clip",
        "Tighten the crop by 5% around the runner while keeping the training or fit cue fully visible.",
    ),
    (
        "automation dialog trigger",
        "Outline only the trigger field inside the same setup dialog.",
    ),
    (
        "release draft notes highlights",
        "Add a highlight behind the existing Highlights heading only.",
    ),
    ("checkout method card debit", "Add a border around the payment-method list only."),
    (
        "purple title payment links",
        "Increase the weight of the Payment Links lettering only.",
    ),
    (
        "laptop discussion presenter green sweater",
        "Tighten the crop by 5% on the presenter without changing whether the laptop is visible.",
    ),
    (
        "train rider bar",
        "Tighten the opening crop slightly while keeping the rider and bar together.",
    ),
    (
        "salted caramel creme wrapper",
        "Increase only the size of the wrapper in frame, keeping its full label visible.",
    ),
    (
        "cover guide general financial services",
        "Enlarge the same PDF cover by 10% without changing edition or destination.",
    ),
    (
        "dresser safety headline anchoring",
        "Enlarge only the anchoring headline on the same still.",
    ),
    (
        "tilted dresser drawers",
        "Tighten the crop around the tilted dresser while keeping every open drawer visible.",
    ),
    (
        "light dark device phone triple camera",
        "Enlarge the same front-and-back phone render by 10% without changing finish.",
    ),
    (
        "black polo model against white",
        "Bold only the first-order phrase in the approved caption.",
    ),
    (
        "shoe Swoosh",
        "Change only the scale of the same shoe against white, keeping the entire sole visible.",
    ),
    (
        "meal family table kitchen counter",
        "Tighten the crop by 5% on the existing scene, keeping the approved table or counter in view.",
    ),
]
SETS = {"message": LIBRARY, "visual": VISUAL}
MODELS = {
    k: Ranker({str(i): doc for i, (doc, _) in enumerate(items)})
    for k, items in SETS.items()
}


def select(local, group, text):
    idx = local.infer(MODELS[group], text)
    local.calls[-1]["catalog"] = group
    return SETS[group][int(idx)][1]


# A peer supplies a possible cue. Resolve the edit against the actual
# control only after the target placement has been selected.
# Each entry requires a peer feature and a compatible base feature.
PEER_TRANSFERS = [
    (
        "drinks",
        r"\b(?:two|several)\b.*\bcups\b",
        "Arrange the same cups in a diagonal grouping without changing cup count or flavors.",
        "Grouping the cups could make the existing choice easier to scan.",
    ),
    (
        "flowers",
        r"\b(?:one|single)\b.*\bcup\b",
        "Add only a floral border around the single cup. Keep the original image intact inside the border.",
        "Borrow the flowers as framing. They could draw attention to the one oolong cup without suggesting a multi-drink order.",
    ),
    (
        "shopping bags.*off",
        r"shoe.*available sizes",
        "Place the existing size-availability sentence first in the shoe caption. Keep the still unchanged.",
        "The large discount above the bags makes one reason to buy stand out. Give Nike’s existing size line that prominence by leading with it, without borrowing the offer. Earlier size checks might help buyers choose shoes they keep.",
    ),
    (
        "cream skirt.*blouse",
        r"polo on a model",
        "Tighten only the crop around the black polo on the same model. Keep the full garment visible.",
        "Borrow the emphasis on the garment filling the frame. A closer view of the polo might help shoppers assess the item before ordering. Keep the existing PIN code condition.",
    ),
    (
        "box at the open rear",
        r"van.*route",
        "Replace only the grey backdrop behind the same white van with a depot loading bay. Keep the title and van unchanged.",
        "Borrow the work setting of the box handoff. A loading bay could help fleet owners picture a daily route before booking a drive. No grant is implied.",
    ),
    (
        "Garmin watch",
        r"Apple Watch",
        "Place a plain contrasting rectangle behind the Apple Watch only. Keep the headline, terms and watch size fixed.",
        "The yellow panel separates the watch from the background. A contrast panel might make the featured Apple product easier to identify without borrowing the saving.",
    ),
    (
        "gift boxes",
        r"2\.5s .*purple gift board",
        "Add a small gift-box icon to the same purple gift board at 2.5s.",
        "Borrow the visual shorthand for gifting. An icon could make the secret gift invitation clearer while leaving eligibility and confirmation unchanged.",
    ),
    (
        "messaging bubble",
        r"0\.5s Samsung.*group chats.*Fold8",
        "Overlay one generic group-chat bubble on the 0.5s cast opening. Keep the Samsung title visible and the rest of the cut unchanged.",
        "Borrow the message symbol to introduce the group-chat topic before the Fold8 title. It could help switchers recognize the subject without implying a new phone feature.",
    ),
    (
        "ear clip",
        r"18\.25s .*clip on the ear",
        "Swap the first half-second with the half-second starting at 18.25s showing the clip on the ear. Keep the audio track and duration fixed.",
        "The handheld close-up makes the clip shape clear. Showing the existing on-ear view first could set expectations about fit before purchase.",
    ),
    (
        "retail scene",
        r"presenter.*checkout",
        "Change only the opening background behind the same presenter to a retail counter. Keep the test-mode checkout demo and duration fixed.",
        "Borrow the retail setting to put the payment task in context. Merchants might recognize why to try the assigned link while still seeing the test-mode instructions.",
    ),
    (
        "sandwich",
        r"Coffee break.*drink",
        "Tighten the crop on the drink in the 0.5s Coffee break opening. Keep the words, phone demo and duration unchanged.",
        "Borrow the close framing of the breakfast in use. Emphasizing the drink might connect the break to the pickup task without suggesting a meal deal.",
    ),
]


def peer_transfer(cue, art, review=None):
    evidence = art["reference"]
    rejected = []
    for feature, required, edit, principle in PEER_TRANSFERS:
        if not re.search(feature, cue["visual"], re.I):
            continue
        if re.search(required, evidence, re.I):
            if review is not None:
                review.update(cue=cue["visual"], principle=principle)
            return edit, rejected
        rejected.append(
            {
                "candidate": edit,
                "reason": "Base lacks required feature",
                "required": required,
            }
        )
    return None, rejected

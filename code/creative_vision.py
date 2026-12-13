"""Captions for the still assets behind funded ads, written from looking at each file.

Each caption below was produced by opening that one image in the coding session and
describing what is visually prominent. No external vision API is called at run time and
none was called to build this file: the session's own file reader renders images, so the
cost is zero tokens of API spend (see evaluation/usage_report.md).

One caption per asset, not per case: 32 stills serve 268 funded cases, so captioning by
case would have meant ~236 redundant inspections of files already seen.

A caption is evidence and is written only from what is visible in the frame. Video assets
are absent on purpose -- extracting the frame at the drop-off timestamp needs ffmpeg,
which is not available here, so those cases say so rather than guess.
"""

# media_path (as stored in ads.media_path) -> one-sentence caption.
CAPTIONS = {
    "media/amul/nashik-scooping-parlour-1931441694681199.jpg":
        "A photo of an Amul ice-cream parlour storefront sits on a flat blue panel under the "
        "headline 'YOUR FAVOURITE FLAVOURS, NOW CLOSER TO YOU.', with the store address in small "
        "capitals at the bottom; the shopfront is brightly lit but the lower half of the frame is "
        "plain blue with scattered cone and tub icons, so no product is visible at full size.",
    "media/amul/parbhani-parlour-1705825387657865.jpg":
        "A red-and-white Amul kiosk with two staff in red uniforms stands centred on a pale blue "
        "sky background under 'ALL OF AMUL. ALL IN ONE PLACE.', with a map pin and the Parbhani "
        "store address below; the shelves behind the counter are stocked but small in frame.",
    "media/apple/android-trade-in-1059952120380116.jpg":
        "A black iPhone is shown front and back on a plain white field with no text overlay, no "
        "price and no trade-in message; lighting is clean studio product photography and the frame "
        "is entirely product, with nothing naming the offer.",
    "media/apple/iphone-trade-in-1446205074020714.jpg":
        "A white iPhone shown front and back on plain white, identical in layout and framing to the "
        "black variant and likewise carrying no text overlay, price or trade-in message.",
    "media/att/bring-your-phone-still-1448495016928983.jpg":
        "On AT&T blue, the price '$25/mo per line for 4 lines' dominates the upper two thirds in "
        "large white type, with legal small print beneath it and four hands holding brightly "
        "coloured phones entering from the bottom edge; the offer is legible but the devices are "
        "cropped at the frame edge.",
    "media/bose/coastal-sport-open-earbuds-2400310990780695.jpg":
        "A two-panel lifestyle shot of a young man wearing navy Bose Sport Open Earbuds, the upper "
        "panel showing him zipping a jacket and the lower a tight crop of the earbud on the ear, "
        "split by the headline 'Flex a cool hue' and the product name; the ear-level close-up makes "
        "the open-ear fit clearly visible.",
    "media/chagee/tiramisu-teas-1-1714832280077078-01.jpg":
        "A single CHAGEE tiramisu milk tea cup with a cocoa-dusted cap is shown as a polaroid on a "
        "grey paper background, annotated in handwritten script with 'layered, creamy, indulgent', "
        "'silky cap & cocoa dusting' and 'tiramisu base'; one drink, calm layout, product fills the "
        "polaroid.",
    "media/chagee/tiramisu-teas-1-1714832280077078-02.jpg":
        "Two CHAGEE cups, a green matcha latte and a tiramisu-capped one, sit side by side in a "
        "single framed photo with handwritten callouts naming both variants and their bases; the "
        "two-product layout makes each cup smaller than in the single-cup version.",
    "media/dailyobjects/stack-leatherette-fit-and-finish-2566306807184176-01.jpg":
        "Six Stack Leatherette phone cases in navy, red, beige, black and grey fan diagonally across "
        "a white background under the small headline 'Stack Leatherette / A Finer Way To Stack'; the "
        "colour range and camera cut-outs are the subject and the frame is clean but busy with "
        "overlapping cases.",
    "media/dailyobjects/stack-leatherette-fit-and-finish-2566306807184176-03.jpg":
        "A woman in a black blazer holds a deep red leatherette-cased phone at waist height, shot in "
        "soft daylight against a pale wall; the case texture and the brand mark on it are visible, "
        "but the phone occupies a small part of a mostly dark, clothing-filled frame.",
    "media/draftkings/battle-royale-app-1697032385453118.jpg":
        "The words 'BATTLE ROYALE' in large white italic caps with a crown sit on a near-black "
        "textured background, with an orange 'INTRODUCING' banner above and a dense block of "
        "gambling-problem legal copy and DraftKings/NFL logos below; no product, app screen or "
        "person appears and the frame is very dark.",
    "media/draftkings/football-season-app-1321092556798997.jpg":
        "Over a dim football-field background, '$50,000 WITH ONE $3 LINEUP' runs down the left while "
        "a real app screenshot of a winning contest lineup with player names and points sits on the "
        "right; the proof-of-winnings screen is legible, under roughly a third of the frame given to "
        "legal small print.",
    "media/flipkart/apparel-first-order-2747340085716616.jpg":
        "A model wears a plain black Nike polo shirt against a white background in a standard catalogue "
        "crop from thigh to head; the garment is clearly shown but there is no text overlay, no offer "
        "and no first-order message anywhere in the frame.",
    "media/flipkart/pet-accessory-first-order-4829636330599991.jpg":
        "A red plastic acupressure twister exercise disc with magnetic nubs photographed alone on "
        "white at an angle, with no text, no branding and no pet or pet accessory visible despite the "
        "asset being filed under pet accessories.",
    "media/ikea/free-kit-family-context-1336231831609815.jpg":
        "A woman holds a power drill across her chest and looks straight at camera under the headline "
        "'Anchoring furniture keeps homes safer', with a toddler playing with blocks beside a white "
        "chest of drawers behind her; the safety message and the drill are prominent in a clean, "
        "evenly lit studio set.",
    "media/ikea/wall-anchoring-general-959169843241535-preview-1881889356124209.jpg":
        "A white chest of drawers tips forward with all four drawers open and spilling contents while "
        "a woman stands beside it raising a finger in warning; there is no headline or text overlay, "
        "so the tipping hazard carries the message visually on its own.",
    "media/linkedin/designed-to-work-1117316390974202.jpg":
        "A man reclines awkwardly across a large sculptural green armchair with a laptop propped on "
        "his knees, overlaid with the headline 'Cut the bull$pend.' and the LinkedIn logo; the "
        "wordplay dollar sign is legible and the pose is the visual joke, in a bright airy office.",
    "media/linkedin/views-without-conversions-1132163459198338.jpg":
        "A woman sits at a café counter beside a steaming pour-over and a mug, glancing off to one "
        "side, under the same 'Cut the bull$pend.' headline and LinkedIn logo; the steam partly "
        "crosses the headline and no product or interface appears.",
    "media/nike/air-monarch-on-and-off-field-1362780035846833.jpg":
        "A single white Nike Air Monarch trainer with navy swoosh is shown in strict side profile on "
        "plain white, no text and no model; the visible Air unit in the heel and the leather panels "
        "are the only detail.",
    "media/nike/air-monarch-work-3422506447952881.jpg":
        "The same Air Monarch side profile in all black on white, where the black-on-black finish "
        "flattens the swoosh and panel lines into near-invisibility compared with the white colourway.",
    "media/nvidia/ai-factory-build-1713723466935127.jpg":
        "A woman with long auburn braids, shot from behind and to the side, slides a gold-fronted "
        "NVIDIA server module into a dark rack; the human hands-on action and the branded module face "
        "are prominent, the frame is tightly cropped and dim apart from the lit module.",
    "media/nvidia/ai-factory-roi-1124811817134233.jpg":
        "An empty data-centre aisle recedes to a vanishing point between racks of gold-fronted NVIDIA "
        "modules over a white raised floor; no person, product close-up or text appears and the "
        "lighting is cool and even.",
    "media/postman/api-platform-finserv-guide-4126846444292440.jpg":
        "On a peach gradient, the headline 'A faster way to tame API sprawl.' sits left above the "
        "subhead 'Platform engineering tips for a growing API footprint.' and a 'Read the guide' "
        "button, with an ebook cover to the right titled 'Platform Engineering for Financial "
        "Services: From API Sprawl to Governed by Default'.",
    "media/postman/api-platform-guide-908447204974668.jpg":
        "Visually identical to the financial-services variant -- same peach gradient, headline, "
        "subhead and 'Read the guide' button -- differing only in the ebook cover title, here the "
        "generic 'API Platform Engineering: From API Sprawl to Governed by Default'.",
    "media/puma/app-early-access-1829335934289583.jpg":
        "Two models in PUMA tracksuits pose in a warm ochre room styled with a vintage boombox, wall "
        "posters and a pedestal fan, in a wide landscape crop with the PUMA cat logo top left; the "
        "set dressing is detailed and no phone, app screen or offer text appears.",
    "media/puma/app-exclusive-drops-1080446293931056.jpg":
        "A woman in a black-and-white PUMA track jacket leans on a white plinth holding a phone "
        "towards camera under magenta studio lighting; the phone is held screen-away so its display "
        "is not visible, and the only text is the PUMA logo.",
    "media/ramp/ai-cost-ownership-2699190287187759.jpg":
        "Over a blurred green background, 'AI costs. Clearer ownership.' tops a mocked-up Ramp "
        "dashboard card reading '$884K spent this week' with a 'Claude Opus 4.6 — $598,400' bar and "
        "floating tiles for highest spend and '984M total tokens consumed'; the figures are legible "
        "at a glance.",
    "media/ramp/ai-spend-visibility-29895819873336825.jpg":
        "The same blurred green treatment carries 'AI spend changed. Know why.' above a denser Ramp "
        "insights card with tabs, '$106K total spend', '$9.51 price per million tokens' and floating "
        "tiles for a Cursor line item and '2.46B output tokens'; more numbers compete for attention "
        "than in the ownership variant.",
    "media/renault/discover-kangoo-28046608111677272.jpg":
        "A white Renault Kangoo Van sits three-quarters front on a grey studio gradient with a spotlit "
        "floor, labelled 'RENAULT KANGOO VAN' top left and the Renault diamond bottom right; the van "
        "is clean and centred with no setting or driver.",
    "media/renault/kangoo-electric-test-drive-958576530566999.jpg":
        "The same white Kangoo is shot on tarmac in front of green and blue painted brickwork under "
        "'RENAULT KANGOO E-TECH ELECTRIC'; the real-world location gives scale, and the headline's "
        "last letters run close to the edge of the building behind.",
    "media/target/airpods-max-sound-waves-3648227128660176.jpg":
        "A pair of cream AirPods Max is shown head-on with concentric orange, lilac and grey arcs "
        "nested inside the headband to suggest sound, under the label 'AirPods Max 2' on a near-white "
        "ground; product and colourways are the whole frame and there is no price or offer.",
    "media/target/apple-watch-series-12-1413050974101019.jpg":
        "A red 'New' flag tops the headline 'The most accurate heart rate sensing in a wearable.' "
        "above two Apple Watch Series 12 units in brown milanese loops, one showing a 62 bpm heart "
        "rate screen and the other its rear sensor lit green, with four lines of study small print "
        "beneath.",
}

UNAVAILABLE_VIDEO = ("Video asset -- frame extraction unavailable (no ffmpeg). "
                     "Recommendation based on drop-off data only.")


def caption(media_path: str | None) -> str | None:
    """Caption for an asset, or None when it is a video or was not inspected.

    media_path may list several frames, one per line; the first is the primary asset.
    """
    if not media_path:
        return None
    return CAPTIONS.get(media_path.split("\n")[0].strip())


def is_video(media_path: str | None) -> bool:
    return bool(media_path) and media_path.split("\n")[0].strip().lower().endswith(".mp4")

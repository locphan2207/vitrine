# Where the stories come from

The owner approved the original list on 29 December 2026 and added Enki Magazine and Mountain Living on
30 December 2026. Everything below was read first-hand on the site itself, or "search results only" where
the site refused our reader. Read a site's rules again before relying on them. About 600 sites were tried
(410 on 29 December, plus ~190 editorial magazines on 30 December), so check here before searching again.

## Collected now

Together about 3 to 4 stories a week. All rules read first-hand.

| Site | Why | A week | What its rules say |
|---|---|---|---|
| Design Milk | Homes by architects and designers, large photos. Two feeds: interior design and architecture | About 1 | [Terms](https://design-milk.com/terms-of-use/): "Photo copyright retained by photo owners". No rule about reposting found |
| Coco Lapine Design | Scandinavian apartments, very large photos. Quiet since 24 October | Under 1 | No rule found on its about or contact pages |
| The Design Chaser | Architect-designed homes | 0.2 | Copyright notice only. No rule about reposting found |
| Enki Magazine | UK architect-designed homes and renovations, minimalist editorial photography (`2500px` full-res). Case studies feed | 0.3 to 0.4 | [Terms & conditions](https://enkimagazine.com/terms-and-conditions/) cover print subscriptions only. No rule about reposting found |
| Mountain Living | Contemporary and mountain architectural homes, `2560px` print-magazine photography. Two feeds: contemporary homes and rustic homes | About 2.3 | Only a privacy policy found on site and in search. No rule about reposting found |

- **Finding no rule isn't a yes.** The photos often belong to photographers or designers. If a site or a
  photographer asks, we take the story down.
- **If a future site forbids copying its text:** setting `"own_headline": true` in `sources.json` makes
  `collect.py` save its new stories as "[Write our own headline]" so we write our own at review.
- **Skipped on purpose:** Design Milk architecture posts that aren't homes, Design Chaser posts without its
  "Homes to Inspire" tag, Enki Magazine non-case-study posts (only its "Case studies" feed is read), Mountain
  Living posts tagged `Native Content`, and posts that say they are sponsored.

## Ask first

Nothing is collected from these until they say yes. The stories we already have from Remodelista and Dezeen
are kept but not shown.

| Site | What its rules say | Read | A week |
|---|---|---|---|
| The Design Files | [FAQ](https://thedesignfiles.net/frequently-asked-questions): "Please email us before reposting our content". It doesn't usually allow its photos elsewhere without payment | First-hand | About 5 |
| Remodelista | [Terms](https://www.remodelista.com/terms-of-service/): no use on another site "except with the express written permission of Remodelista" | First-hand | About 3 |
| [Yellowtrace](https://www.yellowtrace.com.au/) | Content and photos "must not be reproduced without our express prior written permission". Many photos belong to outside studios | Search results only | 1 to 2 |
| [Homestyle](https://homestyle.co.nz/) | New Zealand architectural home tours (`homes` feed, `980px` photos). Footer states "Copyright © 2026 The Pluto Group Limited. Contact us for image licensing." | First-hand | About 1 |
| Dezeen | [Copyright notice](https://www.dezeen.com/copyright-notice/): images generally belong to photographers, architects or designers, so a yes is needed for each story | Search results only | About 1 |

The owner plans to ask The Design Files, Remodelista, Yellowtrace and Homestyle. Not Dezeen: its own yes
wouldn't cover the photos.

## Turned down

- **My Scandinavian Home:** dropped by the owner on 29 December 2026.
- **Addicted 2 Decorating:** dropped by the owner on 29 December 2026 because its photos and content didn't fit
  Vitrine's quality bar.
- **Homeworthy:** some photos looked AI-made, and Vitrine shows real photos only. Six pictures in two home
  stories were all exactly 1672×941 pixels with no camera or photographer details, a size
  [users report from an AI image tool](https://community.openai.com/t/image-generation-resolution-control-in-codex-chatgpt-app-web-broken-since-mid-june/1407532),
  and some lettering on books was garbled. These are strong signs, **not proof**, and another of its stories had
  a named photographer.
- **Apartment Therapy:** [its terms](https://www.apartmenttherapy.com/about/terms) allow personal,
  non-commercial use only (search results only), and more than half its posts aren't about homes.
- **Their rules forbid automated collecting or reposting:**
  [Livingetc, Homes & Gardens, Ideal Home](https://futureplc.com/terms-and-conditions-uk/),
  [Architectural Digest](https://www.condenast.com/user-agreement),
  [House & Garden UK](https://www.condenast.co.uk/terms/),
  [ELLE Decor, House Beautiful, Country Living, Veranda](https://www.hearst.com/-/us-magazines-terms-of-use),
  [Austin Home](https://austinhomemag.com/terms-of-use/) (Hearst),
  [Domino](https://www.ziffdavis.com/terms-of-use),
  [Homes To Love, Your Home and Garden NZ](https://www.aremedia.com.au/terms/),
  [House & Home](https://houseandhome.com/legal/),
  [ArchDaily, Designboom](https://daaily.com/terms-conditions.html),
  [Azure Magazine](https://www.azuremagazine.com/terms-of-use),
  [Gessato](https://www.gessato.com/terms-of-service/),
  [The Spaces](https://thespaces.com/terms-of-service/),
  [The Modern House](https://themodernhouse.com/terms),
  [Complete Home](https://www.completehome.com.au/terms-and-conditions/),
  [Interni Magazine](https://www.mondadori.it/note-legali),
  [Icon](https://www.iconeye.com/terms-conditions),
  [Grand Designs Magazine](https://www.granddesignsmagazine.com/terms-conditions/),
  [Spaces Mag](https://spacesmag.com/terms/),
  [Urdesign](https://www.urdesignmag.com/privacy-policy/),
  [Design Pataki](https://www.designpataki.com/legal/),
  [Sweeten](https://sweeten.com/terms-of-use/), [Frederic](https://fredericmagazine.com/terms),
  [Brownstoner](https://www.brownstoner.com/terms-of-use/), [VISI](https://visi.co.za/terms/),
  [Inigo](https://www.inigo.com/terms-and-conditions), [Minimalissimo](https://minimalissimo.com/terms),
  [One Kindesign](https://onekindesign.com/terms-of-use/).
- **They refuse automated readers or have broken feeds:** Dwell, The Local Project, Emily Henderson, The Nordroom,
  Cup of Jo, Better Homes & Gardens, The Spruce, Planète Déco, Home World Design, Fine Homebuilding, Remodelaholic,
  Young House Love, Est Living (captcha), Habitus Living (no RSS), Contemporist (PHP error in feed), Florida Design
  and Utah Style & Design (403 on image/page requests).
- **They allow a photo with a link, but don't fit:**
  [New England Home](https://nehomemag.com/privacy-policy/) (stamps a `New England HOME` watermark on every photo
  and caps them at 800px wide),
  [The Merrythought](https://themerrythought.com/faqs/) (lately crafts and recipes),
  [Centsational Style](https://centsationalstyle.com/disclaimers-policies/) (a handful of home stories a year),
  [DIY Home Decor](https://shineyourlightblog.com/about_23/disclosure-policies/) (mostly general advice),
  [House of Hepworths](https://www.houseofhepworths.com/all-about-allison/) (nothing since 2019),
  [Polished Habitat](https://www.polishedhabitat.com/disclosure/) (nothing since 2022).
- **Not enough home stories or too personal:** Sight Unseen (mostly product/gift roundups), Ignant (mostly art and
  commercial spaces, ~0.2/week), Vosgesparis (personal essays and design fairs), Hunting for George and Adore
  Magazine (personal renovation diary posts).
- **No photo in the feed:** Yellow Brick Home, Chris Loves Julia, Dans le Lakehouse, Lemon Thistle, Leibal,
  Swoon Worthy, Design Anthology, Atomic Ranch, Home & Design, Aspire Design and Home.
- **No longer active:** Small House Bliss (last post 2016), Manhattan Nest (2022), Making It Lovely (2022),
  Nordic Design (2024).
- **Openly licensed photos:** no interiors magazine or blog was found that offers them.

## Are the photos real?

60 recent photos (six from each feed of the original collected and ask-first sites) were checked on 29 December
2026, plus 17 more on 30 December 2026 across Enki Magazine (Sony A7R V EXIF), Mountain Living (Canon EOS R5 and
Nikon D850 EXIF) and Homestyle (Canon EOS R5 / R5 Mark II EXIF), by eye and by the details stored in each file.
None looked AI-made. Many files had those details removed, so this is a careful look, not proof. Keep looking at
every new photo.

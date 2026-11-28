# Use cases → app views (draft for Vicky to validate)

Each question names the view that answers it. **MVP** = must work for the public WIP release next week.

## Companies (strategy, site selection, partnerships, talent)
| # | Question | View | MVP |
|---|---|---|---|
| C1 | Where is battery (or semiconductor, robotics…) invention clustering in the US? | Map: subcategory, share of US | ✅ |
| C2 | Which metros are most *specialized* in my technology, not just biggest? | Rankings by LQ (min. 20 patents) | ✅ |
| C3 | Who is patenting there — competitors, suppliers, universities to partner with? | Rankings → top assignees per region | ✅ (needs top assignees column) |
| C4 | Is invention in my sector manufacturing-related or mostly software/methods? | Mfg flag filter / share Yes-Partial-No | after Marti's flag |
| C5 | Where is battery R&D growing fastest, and is it near production? | Rankings with growth; later + manufacturing jobs | growth ✅, jobs later |
| C6 | Where is the research base (labs, universities) for my technology, vs. where the patents are? | Research vs. patents | phase D |
| C7 | Which regions are emerging in a strategic technology (AI, quantum, hypersonics)? | Map with CET tags + momentum | partly (CPC rules) |

## Regional governments (economic development, innovation strategy)
| # | Question | View | MVP |
|---|---|---|---|
| G1 | What is my region strong in, relative to the US? | Regional profile: LQ × size scatter | ✅ |
| G2 | How do we compare with peer regions? | Profile: compare up to 3 regions | ✅ |
| G3 | Are our strengths growing or fading? | Profile trend + quadrant (specialization × growth) | trend ✅, quadrant phase E |
| G4 | Which of our strengths are tied to physical manufacturing (jobs potential)? | Profile with mfg flag | after flag |
| G5 | Do our universities' research strengths turn into local patents, or do they leak elsewhere? | Research vs. patents for the region | phase D |
| G6 | Which firms drive our patenting — are we dependent on one or two? | Profile: top assignees + concentration | next |
| G7 | Which strategic (CET) technologies have a foothold here? | Profile filtered to CET tags | ✅ (CPC rules) |

## Screen sketch
```
┌───────────────┬──────────────────────────────────────────────────────────────────┐
│ FILTERS       │  [Map] [Regional profile] [Rankings] [Research vs patents] [About] │
│ Geography     │ ───────────────────────────────────────────────────────────────── │
│ ○ States      │  Technology: [3.1 Batteries & electrochemical storage ▼]          │
│ ● Metros      │  Measure:    [Specialization (LQ) ▼]                              │
│ ○ Counties    │  ┌─────────────────────────────────────────────┐  Top metros      │
│ Tech level    │  │            US map, bubbles = patents         │  1 Detroit  5.1  │
│ [Subcat. ▼]   │  │            colour = LQ                       │  2 Ann Arbor …   │
│ Counting      │  │                                             │  3 …             │
│ ● Main code   │  └─────────────────────────────────────────────┘                  │
│ ○ All codes   │  "LQ > 1: the region's share in this tech is above the US average" │
│ Years ◄──●──► │                                                                    │
│ ☐ Mfg only    │  Regional profile: scatter LQ (y) × patents (x, log), 38 dots      │
│               │  + trend line + table; compare up to 3 regions                    │
│ Feedback ✉    │                                                                    │
└───────────────┴──────────────────────────────────────────────────────────────────┘
```

## Interpretation notes to show in the app
- LQ on small counts is noisy → hide < 20 patents; show counts next to LQs.
- Patents are located where inventors live, not where the factory is.
- Recent filing years are incomplete (grant lag) → shaded / nowcast.
- CET tags overlap and don't add up to the total.

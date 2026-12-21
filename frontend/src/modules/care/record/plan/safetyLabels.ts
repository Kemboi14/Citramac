// Client-held safety plan headings (mockup SP_LABELS). The Kiswahili labels are
// the mockup's draft — shown with a "verify with a qualified translator" warning.
export const SAFETY_LABELS: Record<"en" | "sw", Record<string, string>> = {
  en: {
    // Meeting 2026-12-18: plain, standard wording a newly qualified therapist can
    // use as written — the six Stanley–Brown steps, numbered, in the client's voice.
    title: "My safety plan",
    warning_signs:
      "Step 1 — My warning signs: thoughts, feelings or situations that come before a crisis",
    coping: "Step 2 — Things I can do on my own to calm down or feel better",
    self_talk: "Helpful things I can say to myself",
    places_people_distract: "Step 3 — People and places that help take my mind off things",
    people_to_ask: "Step 4 — People I can ask for help (names and phone numbers)",
    professionals: "Step 5 — Professionals and crisis lines I can call (names and numbers)",
    safer_surroundings: "Step 6 — Making my surroundings safer (what I will remove or lock away)",
    reasons_for_living: "My reasons for living",
    keepsake: "What I keep with this plan (a photo, a letter, an object)",
  },
  sw: {
    title: "Mpango wangu wa usalama",
    warning_signs: "Ishara za tahadhari kwamba shida inaanza",
    coping: "Mambo ninayoweza kufanya mwenyewe kujituliza",
    self_talk: "Maneno ninayoweza kujiambia",
    places_people_distract: "Watu na mahali panaponisaidia kusahau",
    people_to_ask: "Watu ninaoweza kuomba msaada",
    professionals: "Wataalamu na nambari za dharura",
    safer_surroundings: "Kufanya mazingira yangu kuwa salama zaidi",
    reasons_for_living: "Sababu zangu za kuishi",
    keepsake: "Ninachoweka pamoja na mpango huu (picha, barua, kitu)",
  },
};
export const SAFETY_KEYS = [
  "warning_signs",
  "coping",
  "self_talk",
  "places_people_distract",
  "people_to_ask",
  "professionals",
  "safer_surroundings",
  "reasons_for_living",
  "keepsake",
] as const;

/** What the clinician can ask for each part (English; shown to staff, not printed). */
export const SAFETY_PROMPTS: Record<string, string> = {
  warning_signs: "Ask: “How do you know a crisis may be starting? What do you notice first?”",
  coping: "Ask: “What can you do on your own, without anyone else, to get through it?”",
  self_talk: "Ask: “What could you say to yourself that would help in that moment?”",
  places_people_distract: "Ask: “Who or where helps take your mind off things?”",
  people_to_ask: "Ask: “Who could you tell that you are in crisis?” Record their phone numbers.",
  professionals: "Record the clinic, the care coordinator and the crisis line, with numbers.",
  safer_surroundings:
    "Ask about access to means of harm and agree how it will be removed or locked away.",
  reasons_for_living: "Ask: “What matters most to you, and is worth living for?”",
  keepsake: "Optional: something the client keeps with the plan.",
};

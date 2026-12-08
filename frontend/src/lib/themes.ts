/** Attractions linked by topic. Each page of a site in a theme lists the other sites of that theme,
 * nearest first. Matched by attraction name, as the admin shows it. */

type Lang = "it" | "en" | "es" | "fr" | "de";
type Note = Record<Lang, string>;

export const ARCHAEOLOGY = [
  "Tempio di Segesta",
  "Teatro greco di Segesta",
  "Parco archeologico di Selinunte",
  "Cave di Cusa",
  "Area archeologica di Solunto",
  "Himera - Parco archeologico",
  "Isola di Mozia (Mothia)",
  "Museo Archeologico Salinas",
  "Museo del Satiro Danzante",
];

const SAME_PARK: Note = {
  it: "Nello stesso parco archeologico",
  en: "In the same archaeological park",
  es: "En el mismo parque arqueológico",
  fr: "Dans le même parc archéologique",
  de: "Im selben archäologischen Park",
};

/** Why two sites belong together: "from|to" -> short line shown under the linked site. */
const NOTES: Record<string, Note> = {
  "Tempio di Segesta|Teatro greco di Segesta": SAME_PARK,
  "Teatro greco di Segesta|Tempio di Segesta": SAME_PARK,
  "Parco archeologico di Selinunte|Cave di Cusa": {
    it: "Da qui venivano le pietre dei templi",
    en: "Where the stone for the temples came from",
    es: "De aquí salía la piedra de los templos",
    fr: "D'ici venaient les pierres des temples",
    de: "Hier wurden die Steine für die Tempel gebrochen",
  },
  "Cave di Cusa|Parco archeologico di Selinunte": {
    it: "I templi costruiti con queste pietre",
    en: "The temples built with this stone",
    es: "Los templos construidos con esta piedra",
    fr: "Les temples bâtis avec ces pierres",
    de: "Die Tempel aus diesen Steinen",
  },
  "Parco archeologico di Selinunte|Museo Archeologico Salinas": {
    it: "Qui sono esposte le metope dei templi di Selinunte",
    en: "The metopes of Selinunte's temples are shown here",
    es: "Aquí se exponen las metopas de los templos de Selinunte",
    fr: "Les métopes des temples de Sélinonte y sont exposées",
    de: "Hier sind die Metopen der Tempel von Selinunt ausgestellt",
  },
  "Museo Archeologico Salinas|Parco archeologico di Selinunte": {
    it: "Le metope del museo vengono da questi templi",
    en: "The museum's metopes come from these temples",
    es: "Las metopas del museo proceden de estos templos",
    fr: "Les métopes du musée viennent de ces temples",
    de: "Die Metopen des Museums stammen von diesen Tempeln",
  },
  "Himera - Parco archeologico|Museo Archeologico Salinas": {
    it: "Qui sono esposte le teste di leone del Tempio della Vittoria",
    en: "The lion heads of the Temple of Victory are shown here",
    es: "Aquí se exponen las cabezas de león del Templo de la Victoria",
    fr: "Les têtes de lion du temple de la Victoire y sont exposées",
    de: "Hier sind die Löwenköpfe vom Siegestempel ausgestellt",
  },
  "Museo Archeologico Salinas|Himera - Parco archeologico": {
    it: "Le teste di leone del museo vengono da qui",
    en: "The museum's lion heads come from here",
    es: "Las cabezas de león del museo proceden de aquí",
    fr: "Les têtes de lion du musée viennent d'ici",
    de: "Die Löwenköpfe des Museums stammen von hier",
  },
};

export function themeNote(from: string, to: string, lang: string): string | undefined {
  const n = NOTES[`${from}|${to}`];
  if (!n) return undefined;
  return n[(lang.slice(0, 2) as Lang)] ?? n.it;
}

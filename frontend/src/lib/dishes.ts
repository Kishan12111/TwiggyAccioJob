// What: Maps all 46 dataset base dishes into 8 food-art categories.
// Why: Powers retina-crisp local SVG dish thumbnails with zero external URL dependencies.

export type DishCategory =
  | "south_indian"
  | "biryani"
  | "curry"
  | "chaat"
  | "chinese"
  | "salad_bowl"
  | "rolls_paratha"
  | "dessert";

const RULES: Array<[RegExp, DishCategory]> = [
  [/dosa|idli|vada|upma|sambar|lemon rice|coastal/i, "south_indian"],
  [/biryani|jeera rice|khichdi/i, "biryani"],
  [/gulab|rasmalai|brownie|custard|chikki/i, "dessert"],
  [/noodle|manchurian|schezwan|kung pao|fried rice|chilli paneer/i, "chinese"],
  [/chaat|pani puri|bhel|pav bhaji|vada pav|dabeli|chole bhature/i, "chaat"],
  [/salad|bowl|sprouts|quinoa/i, "salad_bowl"],
  [/paratha|roll/i, "rolls_paratha"],
  [/butter chicken|paneer|dal|chettinad|rogan josh|crab|prawn|fish/i, "curry"],
];

export function dishCategory(name: string): DishCategory {
  for (const [re, cat] of RULES) {
    if (re.test(name)) return cat;
  }
  return "curry";
}

"""Estimate recipe nutrition per 100 g and per serving from ingredient lines.

Values per 100 g are typical USDA FoodData Central (SR Legacy) numbers, rounded, entered by hand in FOODS below.
The result is an ESTIMATE: ingredient weights come from the quantities in the recipe (volume -> grams with a per-food density),
and the finished weight is estimated from simple cooking-loss and absorption rules. Lines with no quantity ("salt and pepper",
"to taste", cooking spray) are ignored. Sourdough values are from a printed label.
"""
import re
from fractions import Fraction

# nutrient order used everywhere
KEYS = ["kcal", "fat", "sat", "mono", "poly", "chol", "na", "carb", "fib", "sug", "prot"]

# name | regex (lowercase, searched in the ingredient text) | kcal fat sat mono poly chol na carb fib sug prot | g per cup | g each | extra
# extra: absorb=N (extra water weight per 1 g dry when cooked), slice=g, juice=g per whole fruit, ignore
FOODS_TXT = r"""
vinegar|vinegar | 20 0 0 0 0 0 2 0.9 0 0.4 0 | 239 | 0 |
balsamic|balsamic | 88 0 0 0 0 0 23 17 0 15 0.5 | 255 | 0 |
chicken broth|chicken broth|chicken stock|demi-glace|better than bouillon|bouillon|broth|stock | 8 0.3 0.1 0.1 0.1 1 283 1 0 0.3 1 | 240 | 0 |
gravy|gravy | 25 1 0.4 0.4 0.1 1 300 3 0.1 0.2 0.7 | 240 | 0 |
peanut butter|peanut butter | 588 50 10 24 14.4 0 426 20 6 9 25 | 258 | 0 |
coconut milk|coconut milk | 197 21.3 18.9 0.9 0.2 0 13 2.8 0 1.5 2 | 240 | 0 |
almond paste|almond paste | 458 27 2.6 17 5.5 0 5 47 5 40 9 | 260 | 0 |
brown sugar|brown sugar | 380 0 0 0 0 0 28 98 0 97 0.1 | 213 | 0 |
chipotle|chipotle|adobo | 59 1.5 0.2 0.5 0.6 0 900 10.5 3 6 2 | 240 | 8 |
cayenne|cayenne|red pepper flake|chili flake|crushed red | 318 17.3 3.3 2.7 8.4 0 30 56.6 27.2 10.3 12 | 90 | 0 |
chili powder|chili powder|barbecue spice|spice blend|steak seasoning|seasoned salt|poultry seasoning|lemon pepper|chipotle chile paste|perfect chicken seasoning | 282 14.3 2.5 2.7 8 0 1640 49.7 34.8 7 13.5 | 120 | 0 |
cherry tomato|cherry tomato|cocktail tomato|plum tomato|roma tomato | 18 0.2 0 0 0.1 0 5 3.9 1.2 2.6 0.9 | 180 | 17 |
nugget sourdough|nugget|sourdough| 228 0.9 0 0.3 0.4 0 509 45.6 1.8 0 7.0 | 0 | 57 |
white sandwich bread|sandwich bread|white bread|bread slice|hearty white | 266 3.3 0.7 0.9 1.4 0 491 50.6 2.4 5.7 8.9 | 0 | 32 |
potato bun|potato bun|potato roll | 280 4.5 1.0 1.5 1.5 0 480 50 2 6 9 | 0 | 60 |
hamburger bun|hamburger bun|hamburger roll|sesame seed bun|hoagie roll|hoagie | 279 4.5 1.0 1.4 1.4 0 490 49 2.3 5.5 9.5 | 0 | 75 |
baguette|baguette | 270 1.5 0.4 0.3 0.5 0 580 55 2.5 2.5 9.5 | 0 | 60 |
pita|pita | 275 1.2 0.2 0.2 0.5 0 536 55.7 2.2 1.3 9.1 | 0 | 60 |
flour tortilla|flour tortilla|burrito-size|burrito size | 304 7.7 2.0 3.0 2.0 0 570 49 2.5 3 8.1 | 0 | 70 |
corn tortilla|corn tortilla | 218 2.9 0.4 0.8 1.2 0 45 44.6 6.3 0.9 5.7 | 0 | 24 |
panko|panko|bread crumb|breadcrumb | 395 5.3 1.2 1.6 1.7 0 732 72 4.5 6.2 13.4 | 108 | 0 |
saltine|saltine|cracker | 421 8.8 3 3 2 0 1100 74 3 3 9 | 0 | 3 |
croutons|crouton | 407 6.5 1.5 2 2 0 698 74 4 5 11 | 0 | 0 |
all-purpose flour|all-purpose flour|all purpose flour|flour | 364 1.0 0.2 0.1 0.5 0 2 76.3 2.7 0.3 10.3 | 125 | 0 |
bread flour|bread flour | 361 1.7 0.3 0.2 0.7 0 2 72.5 2.4 0.3 12.0 | 127 | 0 |
cornmeal|cornmeal | 370 3.6 0.5 1.0 1.6 0 5 79 7.3 0.6 8 | 157 | 0 |
cornstarch|cornstarch | 381 0.1 0 0 0 0 9 91.3 0.9 0 0.3 | 128 | 0 |
baking soda|baking soda | 0 0 0 0 0 0 27360 0 0 0 0 | 220 | 0 |
baking powder|baking powder | 53 0 0 0 0 0 10600 27.7 0.2 0 0 | 220 | 0 |
yeast|yeast | 325 7.6 1 4 1.5 0 51 41 27 0 40 | 144 | 0 |
steel-cut oats|steel-cut|steel cut | 379 6.5 1.1 2.1 2.4 0 6 67.7 10.1 1 13.2 | 160 | 0 |
rolled oats|rolled oat|old-fashioned oat|oats | 379 6.5 1.1 2.1 2.4 0 6 67.7 10.1 1 13.2 | 81 | 0 |
cooked rice|cooked basmati|cold cooked|cooked rice|cooked white rice | 130 0.3 0.1 0.1 0.1 0 1 28.2 0.4 0 2.7 | 158 | 0 |
rice|basmati|long-grain rice|white rice|rice | 365 0.7 0.2 0.2 0.2 0 5 80 1.3 0.1 7.1 | 185 | 0 | absorb=1.9
egg noodles|egg noodle|wide egg noodle|chinese egg noodle | 384 4.4 1.1 1.2 1.1 84 14 71.3 3.3 1.6 14.2 | 0 | 0 | absorb=1.1
pasta|rigatoni|spaghetti|linguine|orzo|macaroni|elbow|noodle|pasta|ramen | 371 1.5 0.2 0.2 0.6 0 6 74.7 3.2 2.7 13 | 105 | 0 | absorb=1.2
olive oil|olive oil|extra-virgin olive|extra virgin olive | 884 100 13.8 73.0 10.5 0 2 0 0 0 0 | 216 | 0 |
sesame oil|sesame oil | 884 100 14.2 39.7 41.7 0 0 0 0 0 0 | 216 | 0 |
vegetable oil|vegetable oil|neutral oil|canola oil|corn oil|cooking oil|oil | 884 100 7.4 63.3 28.1 0 0 0 0 0 0 | 216 | 0 |
cooking spray|cooking spray|nonstick spray | 0 0 0 0 0 0 0 0 0 0 0 | 0 | 0 | ignore
ghee|ghee | 876 99.5 61.9 28.7 3.7 256 2 0 0 0 0 | 205 | 0 |
butter|butter | 717 81.1 51.4 21.0 3.0 215 11 0.1 0 0.1 0.9 | 227 | 0 | stick=113
mayonnaise|mayonnaise|mayo|dijonnaise | 680 75 11 18 40 42 635 0.6 0 0.6 1.0 | 220 | 0 |
whole milk|whole milk|milk | 61 3.3 1.9 0.8 0.2 10 43 4.8 0 5.1 3.2 | 244 | 0 |
2% milk|2% milk|low-fat milk|reduced-fat milk | 50 2.0 1.2 0.5 0.1 8 47 4.8 0 5.1 3.3 | 244 | 0 |
skim milk|skim milk|nonfat milk | 34 0.1 0.1 0 0 2 42 5.0 0 5.1 3.4 | 244 | 0 |
buttermilk|buttermilk | 40 0.9 0.5 0.2 0 4 105 4.8 0 4.8 3.3 | 245 | 0 |
sour cream|sour cream | 198 19.4 12.5 5.6 0.7 52 31 4.6 0 3.4 2.4 | 230 | 0 |
heavy cream|heavy cream|heavy whipping|cream | 340 36.1 23.0 10.7 1.4 137 27 2.8 0 2.9 2.8 | 238 | 0 |
half and half|half-and-half|half and half | 131 11.5 7.2 3.3 0.4 36 41 4.3 0 4.3 3.1 | 242 | 0 |
greek yogurt|greek yogurt|greek | 59 0.4 0.1 0.1 0 5 36 3.6 0 3.2 10.2 | 245 | 0 |
yogurt|yogurt | 63 1.6 1.0 0.4 0 6 70 7.0 0 7.0 5.3 | 245 | 0 |
cream cheese|cream cheese | 342 34 19.3 9.8 1.5 110 321 4.1 0 3.8 6.2 | 232 | 0 |
cheddar|cheddar|cougar gold|colby | 403 33.1 18.9 9.4 1.4 105 653 1.3 0 0.5 24.9 | 113 | 0 |
parmesan|parmesan|asiago|romano | 431 28.6 17.3 7.5 0.6 88 1529 4.1 0 0.9 38.5 | 100 | 0 |
mozzarella|mozzarella | 254 16.0 10.1 4.5 0.5 64 619 2.8 0 1.2 24.3 | 113 | 0 |
jack cheese|jack | 373 30.1 19.1 8.7 0.9 89 536 0.7 0 0.5 24.5 | 113 | 0 |
goat cheese|goat cheese | 264 21.1 14.6 5.1 0.5 46 368 1.3 0 0.5 18.5 | 150 | 0 |
blue cheese|blue cheese | 353 28.7 18.7 7.8 0.8 75 1395 2.3 0 0.5 21.4 | 135 | 0 |
american cheese|american cheese | 371 31.0 18.5 8.7 1.4 94 1235 7 0 6 18 | 113 | 0 |
cheese|cheese|quark | 330 25 15 7 1 80 700 2 0 0.5 22 | 113 | 0 |
hard-boiled egg|hard-boiled egg|hard boiled egg|hard-cooked egg|hard cooked egg | 155 10.6 3.3 4.1 1.4 373 124 1.1 0 1.1 12.6 | 0 | 50 |
egg yolk|egg yolk|yolk | 322 26.5 9.6 11.7 3.5 1085 48 3.6 0 0.6 15.9 | 243 | 17 |
egg white|egg white | 52 0.2 0 0 0 0 166 0.7 0 0.7 10.9 | 243 | 33 |
egg|egg | 143 9.5 3.1 3.7 1.9 372 142 0.7 0 0.4 12.6 | 243 | 50 |
ground beef|ground beef|ground chuck|beef, ground|percent beef|-percent beef|% lean | 215 15 5.9 6.7 0.4 68 66 0 0 0 18.6 | 0 | 0 |
chuck roast|chuck|pot roast|blade steak|beef | 203 13.3 5.3 5.9 0.5 65 70 0 0 0 18.5 | 0 | 0 |
flank steak|flank|skirt|top round|sirloin|steak strip|flap meat|steak tip | 160 6.5 2.7 2.8 0.3 55 62 0 0 0 23 | 0 | 0 |
ham|ham steak|ham | 120 4 1.4 1.8 0.4 50 1200 1 0 0 18 | 0 | 0 |
rib-eye|rib-eye|ribeye|strip steak|steak | 235 17 7 7.5 0.6 68 58 0 0 0 19.5 | 0 | 230 |
beef tenderloin|tenderloin roast|beef tenderloin | 195 11 4.3 4.7 0.5 70 55 0 0 0 21 | 0 | 0 |
pork tenderloin|pork tenderloin | 120 3.5 1.2 1.5 0.5 66 48 0 0 0 20.9 | 0 | 0 |
ground pork|ground pork|percent pork|pork | 263 21.2 7.9 9.4 2.3 72 56 0 0 0 16.9 | 0 | 0 |
chicken thigh|chicken thigh|thighs | 121 4.1 1.1 1.3 0.9 130 95 0 0 0 19.7 | 0 | 0 |
chicken breast|chicken breast|chicken cutlet|cutlet | 120 2.6 0.6 0.7 0.5 73 45 0 0 0 22.5 | 0 | 200 |
chicken|chicken | 150 6 1.7 2.3 1.3 90 75 0 0 0 20 | 0 | 0 |
bacon|bacon | 417 40 13.3 19.2 4.7 70 1500 1.3 0 0 12.6 | 0 | 0 |
salt pork|salt pork | 748 80.5 29.5 33 8 86 1684 0 0 0 5.5 | 0 | 0 |
sausage|italian sausage|sweet italian|bratwurst|chorizo | 330 28 10 13 3 70 800 2 0 1 15 | 0 | 0 |
lasagna|beef lasagna|lasagna | 164 8 3.6 3.2 0.5 25 420 14 1 3 8.4 | 245 | 0 |
meatball|meatball | 200 13 5.5 6 0.6 50 600 8 0.5 2 11 | 0 | 28 |
salmon|salmon | 208 13.4 3.1 4.5 3.9 55 59 0 0 0 20.4 | 0 | 170 |
tuna salad|tuna salad | 190 14 2.3 4 6.5 35 330 2 0 1 14 | 0 | 0 |
tuna|albacore|tuna | 128 2.5 0.7 0.6 0.8 42 377 0 0 0 23.6 | 0 | 0 |
anchov|anchov | 210 9.7 2.2 3.8 2.7 85 3668 0 0 0 28.9 | 0 | 4 |
sardine|sardine | 208 11.5 1.5 3.9 5.1 142 307 0 0 0 24.6 | 0 | 0 |
barbacoa|barbacoa | 175 8 3 3.5 0.4 60 450 3 0.5 0.5 21 | 0 | 0 |
onion powder|onion powder | 341 1 0.2 0.1 0.4 0 73 79.1 15.2 6.6 10.4 | 130 | 0 |
garlic powder|garlic powder | 331 0.7 0.2 0 0.3 0 60 72.7 9 2.4 16.6 | 150 | 0 |
garlic|garlic | 149 0.5 0.1 0 0.2 0 17 33.1 2.1 1.0 6.4 | 136 | 3 |
shallot|shallot | 72 0.1 0 0 0 0 12 16.8 3.2 7.9 2.5 | 160 | 40 |
scallion|scallion|green onion | 32 0.2 0 0 0.1 0 16 7.3 2.6 2.3 1.8 | 100 | 15 |
onion|onion|pearl onion | 40 0.1 0 0 0 0 4 9.3 1.7 4.2 1.1 | 160 | 110 |
celery|celery | 16 0.2 0 0 0.1 0 80 3 1.6 1.3 0.7 | 101 | 40 |
carrot|carrot|pea carrot|peas & carrots|matchstick | 41 0.2 0 0 0.1 0 69 9.6 2.8 4.7 0.9 | 128 | 61 |
sweet potato|sweet potato | 86 0.1 0 0 0 0 55 20.1 3.0 4.2 1.6 | 133 | 130 |
potato|potato | 77 0.1 0 0 0.1 0 6 17.5 2.2 0.8 2.0 | 150 | 170 |
tomato paste|tomato paste | 82 0.5 0.1 0.1 0.2 0 98 18.9 4.1 12.2 4.3 | 262 | 0 |
tomato sauce|tomato sauce | 29 0.2 0 0 0.1 0 450 6.6 1.5 3.7 1.3 | 245 | 0 |
marinara|marinara|pizza sauce|pasta sauce | 50 1.8 0.3 0.6 0.5 0 420 7.7 1.7 5.5 1.7 | 250 | 0 |
canned tomato|crushed tomato|diced tomato|whole tomato|canned tomatoes|whole peeled | 32 0.3 0 0 0.1 0 132 7.3 1.9 4.4 1.6 | 245 | 0 |
tomato|tomato | 18 0.2 0 0 0.1 0 5 3.9 1.2 2.6 0.9 | 180 | 123 |
bell pepper|bell pepper|red pepper|green pepper|pepper, bell | 26 0.3 0.1 0 0.1 0 4 6 2.1 4.2 1 | 149 | 150 |
jalape|jalape|serrano|poblano|shishito|chile|hot chili|piquante|pepper ring | 29 0.4 0.1 0 0.1 0 3 6.5 2.8 4.1 0.9 | 90 | 20 |
cucumber|cucumber | 15 0.1 0 0 0 0 2 3.6 0.5 1.7 0.7 | 119 | 300 |
zucchini|zucchini | 17 0.3 0.1 0 0.1 0 8 3.1 1 2.5 1.2 | 124 | 196 |
broccoli|broccoli | 34 0.4 0 0 0.1 0 33 6.6 2.6 1.7 2.8 | 91 | 150 |
brussels|brussel | 43 0.3 0.1 0 0.1 0 25 9 3.8 2.2 3.4 | 88 | 20 |
spinach|spinach | 23 0.4 0.1 0 0.1 0 79 3.6 2.2 0.4 2.9 | 30 | 0 |
bok choy|bok choy | 13 0.2 0 0 0 0 65 2.2 1 1.2 1.5 | 70 | 100 |
cabbage|cabbage|coleslaw|slaw | 25 0.1 0 0 0 0 18 5.8 2.5 3.2 1.3 | 70 | 0 |
romaine|romaine|lettuce | 17 0.3 0 0 0.1 0 8 3.3 2.1 1.2 1.2 | 47 | 100 |
mushroom|mushroom|cremini|bella | 22 0.3 0 0 0.2 0 5 3.3 1 2 3.1 | 70 | 18 |
corn|corn kernel|ear corn|corn | 86 1.4 0.2 0.4 0.6 0 15 19 2.7 6.3 3.3 | 154 | 90 |
pea|peas|pea | 77 0.4 0.1 0 0.2 0 3 14 5.7 5.6 5.4 | 145 | 0 |
avocado|avocado | 160 14.7 2.1 9.8 1.8 0 7 8.5 6.7 0.7 2 | 150 | 136 |
banana|banana | 89 0.3 0.1 0 0.1 0 1 22.8 2.6 12.2 1.1 | 150 | 118 |
apple|apple | 52 0.2 0 0 0.1 0 1 13.8 2.4 10.4 0.3 | 125 | 182 |
lemon juice|lemon juice|juice from lemon|juiced|lemon wedge|lemon | 22 0.2 0 0 0.1 0 1 6.9 0.3 2.5 0.4 | 244 | 0 | juice=48
lime juice|lime juice|lime | 25 0.1 0 0 0 0 2 8.4 0.4 1.7 0.4 | 242 | 0 | juice=30
orange zest|zest|orange | 97 0.3 0 0 0 0 3 25 10.6 0 1.5 | 100 | 6 |
blueberr|blueberr | 57 0.3 0 0.1 0.1 0 1 14.5 2.4 10 0.7 | 148 | 0 |
raspberr|raspberr|cranberr | 52 0.7 0 0.1 0.4 0 1 11.9 6.5 4.4 1.2 | 123 | 0 |
apricot|apricot | 48 0.4 0 0.1 0.1 0 1 11.1 2 9.2 1.4 | 155 | 35 |
raisin|raisin | 299 0.5 0.1 0 0.1 0 11 79.2 3.7 59 3.1 | 145 | 0 |
artichoke|artichoke | 47 0.3 0 0 0.1 0 400 10.5 5 1 2.9 | 170 | 0 |
cilantro|cilantro|parsley|basil|mint|chive|tarragon|sage|rosemary|dill | 28 0.6 0.1 0.1 0.1 0 50 4.5 3 0.7 2.5 | 16 | 0 | bunch=30
thyme|thyme | 276 7.4 2.7 0.5 2.2 0 55 63.9 37 1.7 9.1 | 28 | 0 | sprig=0.5
oregano|oregano|marjoram|za'atar|zaatar|za atar | 265 4.3 1.6 0.7 1.9 0 25 69 42.5 4 9 | 40 | 0 |
cumin|cumin | 375 22.3 1.5 14 3.3 0 168 44.2 10.5 2.3 17.8 | 100 | 0 |
cinnamon|cinnamon | 247 1.2 0.3 0.1 0.1 0 10 80.6 53.1 2.2 4 | 125 | 0 |
paprika|paprika | 282 12.9 2.1 1.7 6.9 0 68 54 34.9 10.3 14.1 | 108 | 0 |
coriander|coriander | 298 17.8 1 13 1.8 0 35 54 41.9 0 12.4 | 90 | 0 |
black pepper|black pepper|ground pepper|pepper | 251 3.3 1.4 0.7 1.0 0 20 64 25.3 0.6 10.4 | 100 | 0 |
nutmeg|nutmeg|allspice|clove | 400 20 14 3 1 0 100 60 25 10 6 | 100 | 0 |
ginger|ginger | 80 0.8 0.2 0.2 0.2 0 13 17.8 2 1.7 1.8 | 96 | 0 |
msg|msg | 0 0 0 0 0 0 12300 0 0 0 0 | 0 | 0 |
kosher salt|kosher salt|sea salt|flaky | 0 0 0 0 0 0 38758 0 0 0 0 | 144 | 0 |
salt|salt | 0 0 0 0 0 0 38758 0 0 0 0 | 288 | 0 |
sugar|confectioner|powdered sugar|granulated sugar|sugar | 387 0 0 0 0 0 1 100 0 100 0 | 200 | 0 |
honey|honey|agave|maple syrup | 304 0 0 0 0 0 4 82.4 0.2 82.1 0.3 | 340 | 0 |
molasses|molasses | 290 0.1 0 0 0 0 37 74.7 0 74.7 0 | 328 | 0 |
vanilla|vanilla | 288 0.1 0 0 0 0 9 12.7 0 12.7 0 | 208 | 0 |
cocoa|cocoa | 228 13.7 8.1 4.5 0.4 0 21 57.9 33.2 1.8 19.6 | 86 | 0 |
chocolate chip|chocolate chip|chocolate chunk|semisweet|chocolate | 479 30 17.8 9.2 1.0 0 11 63.9 5.9 51.5 4.2 | 170 | 0 |
espresso|espresso|coffee | 353 0.5 0 0 0 0 74 75 0 0 12 | 90 | 0 |
gelatin|gelatin | 335 0 0 0 0 0 196 0 0 0 85.6 | 0 | 7 |
peanut|peanut | 585 49.7 6.9 24.6 15.6 0 18 21.5 8 4.2 23.7 | 146 | 0 |
walnut|walnut | 654 65.2 6.1 8.9 47.2 0 2 13.7 6.7 2.6 15.2 | 117 | 0 |
almond|almond | 579 49.9 3.8 31.6 12.3 0 1 21.6 12.5 4.4 21.2 | 143 | 0 |
tahini|tahini | 595 53.8 7.5 20 23.5 0 115 21.2 9.3 0.5 17 | 240 | 0 |
sesame seed|sesame seed|furikake|poppy seed | 560 47 7 18 21 0 30 25 13 0.5 18 | 144 | 0 |
black bean|black bean | 91 0.3 0.1 0 0.1 0 238 16.6 5.4 0.3 6.0 | 172 | 0 |
pinto bean|pinto bean|refried bean|beans | 94 0.9 0.2 0.2 0.3 0 240 17 5.5 0.5 5.6 | 172 | 0 |
split pea|split pea|green split | 352 1.2 0.2 0.2 0.5 0 15 63.7 25.5 8 23.8 | 196 | 0 |
red wine|red wine|wine|sherry|brandy | 85 0 0 0 0 0 4 2.6 0 0.6 0.1 | 235 | 0 |
beer|beer|lager|ale | 43 0 0 0 0 0 4 3.6 0 0 0.5 | 240 | 0 |
bourbon|bourbon|whiskey | 231 0 0 0 0 0 0 0 0 0 0 | 240 | 0 |
soy sauce|soy sauce|black bean sauce | 53 0.6 0.1 0.1 0.3 0 5493 4.9 0.8 0.4 8.1 | 255 | 0 |
worcestershire|worcestershire | 78 0 0 0 0 0 1000 19 0 10 0 | 280 | 0 |
fish sauce|fish sauce|oyster sauce | 40 0 0 0 0 0 5000 7 0 3 4 | 288 | 0 |
hot sauce|hot sauce|sriracha | 60 0.5 0.1 0.1 0.2 0 1950 11 1 8 1.5 | 280 | 0 |
ketchup|ketchup | 101 0.1 0 0 0 0 907 27.4 0.3 21.3 1 | 270 | 0 |
mustard|mustard | 60 3.3 0.2 2 0.7 0 1135 5.8 4 1.2 3.7 | 250 | 0 |
salsa|salsa | 36 0.2 0 0 0.1 0 700 7 1.5 4 1.5 | 259 | 0 |
barbecue sauce|barbecue sauce|steak sauce|sauce | 140 0.5 0.1 0.1 0.2 0 900 33 0.5 25 1 | 260 | 0 |
curry paste|curry paste | 130 7 1.5 2 3 0 3000 14 4 5 3 | 260 | 0 |
pickle|cornichon|caper|relish|brine | 12 0.2 0 0 0.1 0 1200 2 1 1 0.5 | 140 | 0 |
pizza dough|pizza dough | 270 3 0.5 1 1.2 0 520 52 2.5 1.5 9 | 0 | 0 |
bay leaf|bay leaf|bay leave|cooking spray-x | 0 0 0 0 0 0 0 0 0 0 0 | 0 | 0 | ignore
pickle|pickle chip|pickle | 12 0.2 0 0 0.1 0 1200 2 1 1 0.5 | 140 | 0 |
water|water|ice | 0 0 0 0 0 0 0 0 0 0 0 | 240 | 0 | water
"""

class Food:
    __slots__ = ("name", "rx", "v", "cup", "each", "extra")

STEMS = {"jalape", "brussel", "blueberr", "raspberr", "cranberr", "anchov", "mushroom", "chocolate chip", "chocolate chunk", "-percent beef", "percent beef", "% lean", "za atar"}
def _kw(k):
    k = k.strip()
    if k in STEMS or k.endswith("-") or k.startswith("%"): return "(?<![a-z])" + re.escape(k)
    return "(?<![a-z])" + re.escape(k) + "(?:s|es)?(?![a-z])"

def _load():
    out = []
    for line in FOODS_TXT.strip().splitlines():
        parts = [p.strip() for p in line.split("|")]
        name = parts[0]
        # parts[1] holds the first keyword; keywords may continue as extra '|' items before the numbers: find numbers part
        # format: name | kw1 | kw2 | ... | nums | cup | each | extra
        nums_i = next(i for i, p in enumerate(parts) if i >= 1 and re.match(r"^-?[\d.]+( -?[\d.]+){10}$", p))
        kws = [k for k in [name] + parts[1:nums_i] if k]
        f = Food(); f.name = name
        f.rx = re.compile("|".join(_kw(k) for k in kws))
        f.v = [float(x) for x in parts[nums_i].split()]
        f.cup = float(parts[nums_i + 1]); f.each = float(parts[nums_i + 2])
        f.extra = parts[nums_i + 3] if len(parts) > nums_i + 3 else ""
        out.append(f)
    return out
FOODS = _load()
BREAD_NOTE = "sourdough"

UF = {"½": "1/2", "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}
def _num(s):
    s = s.strip()
    if " " in s:
        w, f = s.split(); return int(w) + float(Fraction(f))
    return float(Fraction(s))

UNIT = {"cup": "cup", "cups": "cup", "c": "cup", "tbsp": "tbsp", "tablespoon": "tbsp", "tablespoons": "tbsp", "tbsps": "tbsp", "tbs": "tbsp",
        "tsp": "tsp", "teaspoon": "tsp", "teaspoons": "tsp", "tsps": "tsp", "oz": "oz", "ounce": "oz", "ounces": "oz", "lb": "lb", "lbs": "lb",
        "pound": "lb", "pounds": "lb", "g": "g", "gram": "g", "grams": "g", "gr": "g", "kg": "kg", "ml": "ml", "clove": "clove", "cloves": "clove",
        "can": "can", "cans": "can", "slice": "slice", "slices": "slice", "stick": "stick", "sticks": "stick", "bunch": "bunch", "sprig": "sprig",
        "sprigs": "sprig", "pinch": "pinch", "dash": "dash", "package": "package", "packages": "package", "packet": "packet", "bag": "bag", "jar": "jar",
        "quart": "quart", "quarts": "quart", "pint": "pint", "head": "head", "rib": "each", "ribs": "each", "stalk": "each", "stalks": "each",
        "leaf": "each", "leaves": "each", "strip": "each", "strips": "each", "fillet": "each", "fillets": "each"}

def match_food(text):
    t = text.lower()
    for f in FOODS:
        if f.rx.search(t): return f
    return None

NUMR = r"(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)"

def paren_total(paren):
    for p in paren:
        m = re.search(NUMR + r"(?:\s*(?:-|to)\s*" + NUMR + r")?[- ]?(pounds?|lbs?|ounces?|oz)\b", p, re.I)
        if m:
            v = _num(m.group(1))
            if m.group(2): v = (v + _num(m.group(2))) / 2
            return v * (453.6 if m.group(3).lower().startswith(("p", "lb")) else 28.35), bool(re.search(r"\beach\b", p, re.I))
    return None, False

def parse_line(line):
    """Return (grams, food, note) for one ingredient line; grams None if it can't be weighed."""
    s = re.sub(r"^\s*[-*]\s*(\[.\]\s*)?", "", line).strip()
    s = re.sub(r"\*\*|__", "", s)
    for k, v in UF.items(): s = re.sub(rf"(\d)\s*{k}", rf"\1 {v}", s).replace(k, v)
    s = re.sub(r"^(?:a\s+)?(?:scant|generous|heaping|rounded)\s+", "", s, flags=re.I)
    s = re.sub(r"^a\s+(?=\d)", "", s, flags=re.I)
    low = s.lower()
    if re.match(r"^for the [a-z ]+:|^[a-z' ]+:\s+(about )?\d.*per lb", low): return None, None, "skipped (composite)"
    if re.search(r"\bto taste\b|^salt and pepper|^salt & pepper|^\s*(kosher )?salt\s*$|for serving|for dusting|for the pan|for greasing|optional\b", low) and not re.match(r"^\d", low):
        return None, None, "skipped (to taste)"
    m = re.match(r"^(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?))?\s*(.*)$", s)
    if not m: return None, None, "no quantity"
    q1 = _num(m.group(1)); q = q1 if not m.group(2) else (q1 + _num(m.group(2))) / 2
    rest = m.group(3)
    # explicit package weight: "(14.5-ounce) can", "(7 oz)"
    pk = re.match(r"^\(?\s*" + NUMR + r"(?:\s*-?\s*(?:to)?\s*-?\s*" + NUMR + r")?[- ]?(ounce|ounces|oz|pound|pounds|lb|g|gram|grams)\b\)?\s*(.*)$", rest, re.I)
    pkg_g = None
    if pk:
        val = _num(pk.group(1)); 
        if pk.group(2): val = (val + _num(pk.group(2))) / 2
        u = pk.group(3).lower()
        pkg_g = val * (28.35 if u.startswith(("oz", "ounce")) else 453.6 if u in ("pound", "pounds", "lb") else 1)
        rest = pk.group(4)
    m2 = re.match(r"^(fluid\s+)?([A-Za-z]+)\.?\s+(.*)$", rest)
    unit = ""; body = rest
    if m2 and m2.group(2).lower() in UNIT:
        unit = UNIT[m2.group(2).lower()]; body = m2.group(3)
        if m2.group(1): unit = "floz"
    elif re.match(r"^([A-Za-z]+)\.?$", rest) and rest.lower() in UNIT:
        unit = UNIT[rest.lower()]; body = ""
    body = re.sub(r"^of\s+", "", body)
    ptxt = body
    paren = re.findall(r"\(([^)]*)\)", body)
    namepart = re.sub(r"\([^)]*\)", " ", body)
    namepart = re.split(r",|;| plus ", namepart)[0] if not re.search(r"juice|zest", body.lower()) else body.split(",")[0]
    # weight stated in parentheses after the name, e.g. "10 ounces tuna (about 1 1/2 cans)" is ignored; "one 7 oz bag" handled by pkg_g
    f = match_food(namepart) or match_food(body)
    if f is None: return None, None, "unmatched"
    # special: lemon/lime used as juice or zest
    each = f.each
    extra = dict(x.split("=") if "=" in x else (x, "1") for x in f.extra.split()) if f.extra else {}
    if f.name in ("lemon juice", "lime juice"):
        if unit == "" and ("juice" in low or "juiced" in low): grams = q * float(extra.get("juice", 40))
        elif unit == "" and "zest" in low: grams = q * 6
        elif unit in ("tbsp", "tsp", "cup", "oz"): grams = None
        else: grams = q * float(extra.get("juice", 40))
        if grams is not None: return grams, f, ""
    if "zest" in low and f.name in ("lemon juice", "lime juice", "orange zest"):
        return q * (6 if unit == "" else 2), f, ""
    if unit == "g": return q, f, ""
    if unit == "kg": return q * 1000, f, ""
    if unit == "oz": return q * 28.35, f, ""
    if unit == "lb": return q * 453.6, f, ""
    if unit == "floz": return q * 29.6 * (f.cup / 240 if f.cup else 1), f, ""
    cup = f.cup or 240
    if unit == "cup" and f.name == "vegetable oil" and q >= 0.75: return q * cup * 0.15, f, "frying oil, 15% absorbed"
    if unit == "cup": return q * cup, f, ""
    if unit == "tbsp": return q * cup / 16, f, ""
    if unit == "tsp": return q * cup / 48, f, ""
    if unit == "ml": return q * cup / 236.6, f, ""
    if unit == "pint": return q * cup * 2, f, ""
    if unit == "quart": return q * cup * 4, f, ""
    if unit in ("pinch", "dash"): return q * 0.4, f, ""
    if unit == "clove": return q * (3 if f.name == "garlic" else 3), f, ""
    if unit == "sprig": return q * float(extra.get("sprig", 0.8)), f, ""
    if unit == "bunch": return q * float(extra.get("bunch", 30)), f, ""
    if unit == "stick": return q * float(extra.get("stick", 113)), f, ""
    if unit in ("can", "package", "bag", "jar", "packet"):
        if pkg_g: return q * pkg_g, f, ""
        defaults = {"can": 400, "package": 340, "bag": 340, "jar": 300, "packet": 7}
        return q * defaults[unit], f, "assumed package size"
    if unit == "slice":
        return q * (f.each or 30), f, ""
    if unit == "head": return q * 500, f, ""
    if unit == "each" or unit == "":
        pt, pt_each = paren_total(paren)
        if pt and not pkg_g:
            return pt * (q if pt_each else 1) * (0.65 if "bone-in" in low else 1), f, ""
        if pkg_g and unit == "": return q * pkg_g * (0.65 if "bone-in" in low else 1), f, ""
        if f.each:
            if f.name == "flour tortilla" and re.search(r"\b[5-7]-inch", low): return q * 32, f, ""
            return q * f.each, f, ""
        # fall back to parenthetical grams/ounces "(about 8 oz)"
        pm = re.search(r"(\d+(?:\.\d+)?)\s*(oz|ounce|ounces|g)\b", " ".join(paren), re.I)
        if pm: return q * float(pm.group(1)) * (28.35 if pm.group(2).lower().startswith("o") else 1), f, ""
        tm = re.search(NUMR + r"(?:\s*(?:-|to)\s*" + NUMR + r")?[- ]?(pounds?|lbs?|ounces?|oz)\b", s.split(",", 1)[1] if "," in s else "", re.I)
        if tm:
            v = _num(tm.group(1)); v = (v + _num(tm.group(2))) / 2 if tm.group(2) else v
            return v * (453.6 if tm.group(3).lower().startswith(("p", "lb")) else 28.35), f, ""
        return None, f, "no weight for count"
    return None, f, f"unit {unit}"

LEAN = {80: [254, 20, 7.9, 8.6, 0.5, 71, 66, 0, 0, 0, 17.2], 85: [215, 15, 5.9, 6.7, 0.4, 68, 66, 0, 0, 0, 18.6],
        90: [176, 10, 3.9, 4.5, 0.3, 65, 66, 0, 0, 0, 19.4], 93: [152, 8, 3.3, 3.5, 0.2, 62, 66, 0, 0, 0, 20.0]}

def estimate(ing_lines, text_for_method=""):
    """ing_lines: list of ingredient strings. Returns dict with totals per KEYS, raw_g, cooked_g, notes list."""
    tot = [0.0] * len(KEYS); raw = 0.0; add_w = 0.0; unmatched = []; counted = 0
    for line in ing_lines:
        g, f, note = parse_line(line)
        if f is not None and "ignore" in f.extra: continue
        if g is None or f is None:
            if note not in ("skipped (to taste)", "no quantity"): unmatched.append((line.strip(), note))
            elif note == "no quantity" and re.search(r"[a-z]{3,}", line): unmatched.append((line.strip(), note))
            continue
        extra = dict(x.split("=") if "=" in x else (x, "1") for x in f.extra.split()) if f.extra else {}
        if "ignore" in extra: continue
        counted += 1
        if f.name == "water":
            raw += g; continue
        raw += g
        vals = f.v
        if f.name == "ground beef":
            pm = re.search(r"(\d{2})\s*[- ]?\s*(?:percent|%)", line.lower())
            if pm and int(pm.group(1)) in LEAN: vals = LEAN[int(pm.group(1))]
        for i, val in enumerate(vals): tot[i] += val * g / 100.0
        if "absorb" in extra: add_w += g * float(extra["absorb"])
    # cooked weight
    t = text_for_method.lower()
    factor = 1.0
    if re.search(r"muffin|cookie|biscuit|bread|brownie|cake|pretzel|knot|bars?\b|pudding", t[:200]) or re.search(r"\bbake\b.*(muffin|cookie|biscuit|loaf|cake|brownie)", t):
        factor = 0.9
    elif re.search(r"braise|simmer|stew|soup|chili", t): factor = 0.9
    elif re.search(r"roast|grill|broil|sear|bake|fry|saut|skillet|pan", t): factor = 0.8
    cooked = (raw + add_w) * factor
    res = dict(zip(KEYS, tot)); res["raw_g"] = raw; res["cooked_g"] = cooked; res["unmatched"] = unmatched; res["counted"] = counted
    return res

def per(res, grams):
    """Scale totals to `grams` of finished food."""
    k = grams / res["cooked_g"] if res["cooked_g"] else 0
    return {n: res[n] * k for n in KEYS}

def fmt_table(vals, cal_round=0):
    def g(x, nd=0): return f"{round(x, nd):g} g" if nd else f"{int(round(x))} g"
    def mg(x): return f"{int(round(x))} mg"
    def one(x): return f"{x:.1f}".rstrip("0").rstrip(".") + " g" if x < 10 else f"{int(round(x))} g"
    rows = [("Calories", f"{int(round(vals['kcal']))}", "Cholesterol", mg(vals["chol"])),
            ("Fat", one(vals["fat"]), "Sodium", mg(vals["na"])),
            ("Saturated", one(vals["sat"]), "Carbs", one(vals["carb"])),
            ("Trans", "0 g", "Dietary Fiber", one(vals["fib"])),
            ("Monounsaturated", one(vals["mono"]), "Sugar", one(vals["sug"])),
            ("Polyunsaturated", one(vals["poly"]), "Protein", one(vals["prot"]))]
    out = "| Nutrient | Amount | Nutrient | Amount |\n|---|---|---|---|\n"
    out += "\n".join(f"| {a} | {b} | {c} | {d} |" for a, b, c, d in rows)
    return out

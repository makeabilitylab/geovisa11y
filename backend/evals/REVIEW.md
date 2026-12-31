# Test cases

80 cases, 20 of them held back (marked H). The held-back cases are not used while tuning prompts.

Edit `cases.json` to change a case. This page is only for reading.

Run the tests from `backend` with `python evals/run.py --label NAME`. Wording goals, such as labeling general knowledge, are listed here but not scored yet.

## Notes

- **find-extremum-3**: Maryland has both Baltimore City and Baltimore County, and the database calls both "Baltimore". The top one is the city.
- **aggregate-3**: Uses the state's population divided by its area, not the average of its county values (141.49).
- **filter-3**: Uses the same kind of state figure as aggregate-3.
- **cluster-3**: More than one group is right. Accept any six connected states that include Mississippi, Louisiana and Arkansas. This case is checked in code, without the model.
- **pattern-1**: Names can vary between runs. Accept any state from the right cluster.
- **pattern-2**: Names can vary between runs. Accept any state from the right cluster.
- **outlier-1**: Five states are outliers. The app gives three as examples, so any three are right.
- **pattern-5**: Other examples from the South and extra detail about gas or oil are fine.
- **pattern-6**: New York, North Carolina, Pennsylvania, Virginia and West Virginia are low-density outliers, so mentioning them is right.
- **sort-5**: States with equal values can be numbered one place apart. Accept either number.
- **spatial-relationships-1**: The database also lists Michigan, which only touches Illinois in Lake Michigan. Accept answers with or without it.
- **spatial-relationships-3**: The database also lists Michigan, which only touches Illinois in Lake Michigan. Accept answers with or without it.

## Map Action

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Go to Boston | density, no focus | Moves the map to Boston, Massachusetts. |
| 2 | take me to Tx | density, Florida | Moves the map to Texas. |
| 3 H | Take me to Siatle | density, Walla Walla County, Washington | Moves the map to Seattle, Washington, despite the typo. |
| 4 | take me to washington dc | fuel, Ohio and Illinois | Moves the map to the District of Columbia, not Washington state. |
| 5 | Take me to Westchester county | density, New York County, New York | Moves the map to Westchester County, New York. |
| 6 H | can you zoom to VT? | fuel, Georgia | Moves the map to Vermont. |

## Retrieve

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | What's the population density of Vermont? | density, no focus | Vermont has 69.85 people per square mile. |
| 2 | what's the population density here | density, Texas | Texas has 111.93 people per square mile. |
| 3 | population density? | density, Idaho | Idaho has 22.43 people per square mile. |
| 4 | what is the population density here? | density, Kendall County, Texas | Kendall County, Texas has 68.50 people per square mile. |
| 5 | What is the percentage of underserved populations? | underserved, Texas | 86.5% of the population in Texas is underserved. |
| 6 H | what is the population density of Washington DC? | density, no focus | The District of Columbia has 10,970.53 people per square mile. |
| 7 | What is the population here? | density, Arizona | Arizona has a population of 7,359,197. |

## Compare

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Which state has higher population density, Louisiana or South Dakota? | density, no focus | Louisiana (107.39 people per square mile) is higher than South Dakota (11.74). |
| 2 H | compare populationdesities of Arizona and KY | density, Illinois | Kentucky (114.04 people per square mile) is higher than Arizona (63.11). |
| 3 | compare broadband access of west virginia and mississippi | broadband, West Virginia | 12.3% of people in Mississippi lack broadband or computer access, compared with 10.5% in West Virginia. |
| 4 H | Give me a comparison of the population density here vs illinois | density, Ohio | Ohio (288.18 people per square mile) is higher than Illinois (229.81). |
| 5 | How does Arizona compare to its neighboring states? | density, New York | Arizona has 63.11 people per square mile. California (252.51) is higher; Colorado (55.68), Utah (39.76), Nevada (28.26) and New Mexico (17.41) are lower. |

## Find Extremum

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Which state has the highest population density? | density, no focus | The District of Columbia has the highest population density, with 10,970.53 people per square mile. |
| 2 | what state has the highest underserved population? | underserved, Texas | West Virginia has the highest underserved population, at 96.6%. |
| 3 | which county has the highest population density? | density, Maryland (counties showing) | Baltimore City has the highest population density in Maryland, with 7,221.45 people per square mile. |
| 4 H | which county in maine has the lowest population density? | density, Florida | Piscataquis County has the lowest population density in Maine, with 4.28 people per square mile. |
| 5 | What is the greatest population density? | density, Connecticut | The District of Columbia has the highest population density, with 10,970.53 people per square mile. |
| 6 | what is the state that has the most underserved population and also the most people lacking broadband access? | underserved, no focus | No single state is highest on both. West Virginia has the most underserved population (96.6%), and Mississippi has the most people lacking broadband or computer access (12.3%). |

## Aggregate

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | What's the average population density? | density, no focus | The average across all states is 429.62 people per square mile. |
| 2 | What's the average population density? | density, Wyoming | The average across all states is 429.62 people per square mile. Offers Wyoming (5.95). |
| 3 | what's the average population density in minnesota | density, Ramsey County, Minnesota | Minnesota has 71.52 people per square mile. |
| 4 | which state has the exact median population density across all 50 states? | density, no focus | Wisconsin is the median, with 108.59 people per square mile. The data covers 48 states and DC, without Alaska and Hawaii. |
| 5 H | What's the average percentage of households using gas? | fuel, no focus | On average, 53.2% of households in a state use gas heating. |

## Filter

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Which states have density over 300 people/sqm? | density, no focus | Nine: District of Columbia, New Jersey, Rhode Island, Massachusetts, Connecticut, Maryland, Delaware, New York and Florida. |
| 2 | can you print out the states that have a greater pop density than Washington? | density, Wyoming | 21 are higher than Washington (115.69): District of Columbia, New Jersey, Rhode Island, Massachusetts, Connecticut, Maryland, Delaware, New York, Florida, Pennsylvania, Ohio, California, Illinois, Virginia, North Carolina, Indiana, Georgia, Michigan, South Carolina, Tennessee and New Hampshire. |
| 3 | which counties in this state have higher population density than the average population density of the state? | density, Worcester County, Massachusetts | Five are above the Massachusetts figure of 895.30: Suffolk, Middlesex, Norfolk, Essex and Bristol. |
| 4 | Which states use non-electric heating sources? | fuel, no focus | 34 mainly use a fuel other than electricity: 31 use gas, and Maine, New Hampshire and Vermont use oil. |
| 5 H | Which states have less than 5% of people lacking broadband? | broadband, no focus | Three: New Hampshire (4.6%), Utah (4.7%) and Washington (4.7%). |

## Sort

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Top 5 states with the highest population density? | density, no focus | District of Columbia (10,970.53), New Jersey (1,257.54), Rhode Island (1,058.38), Massachusetts (895.30) and Connecticut (745.78). |
| 2 | What is the top three states with underserved population | underserved, Texas | West Virginia (96.6%), Vermont (95.4%) and Mississippi (92.5%). |
| 3 | tell me the top 5 states lacking broadband access. | broadband, no focus | Mississippi (12.3%), Louisiana (11.8%), New Mexico (11.3%), West Virginia (10.5%) and Arkansas (10.4%). |
| 4 | which are the states with lower population density | density, no focus | Lists the lowest first: Wyoming (5.95), Montana (7.50), North Dakota (11.26), South Dakota (11.74) and New Mexico (17.41). |
| 5 | what are the ranking of montana, wyoming and their neighboring states in terms of lacking broadband access within the US? are they the most needed? or somewhere in the middle | broadband, no focus | Montana ranks 10th (8.5%) and Wyoming 16th (7.9%) of 49 for people lacking access. Their neighbors: South Dakota 13th, North Dakota 14th, Nebraska 27th, Idaho 37th, Colorado 43rd and Utah 47th. So they are in the upper half, but not the most in need. |
| 6 H | which counties have the highest ratio of gas vs all other fuel types in vermont | fuel, Michigan | Chittenden (65.2%), Franklin (42.6%) and Lamoille (35.3%) have the highest share of households using gas. |

## Cluster

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Which state has a similar population density to Oregon? | density, no focus | Maine (44.32) is the closest to Oregon (44.06), followed by Utah (39.76) and Kansas (35.91). |
| 2 | Which states are similar to this one in broadband access? | broadband, Ohio | Indiana, Iowa and Pennsylvania (all 7.8%) and North Carolina (7.6%) are the closest to Ohio (7.7%). |
| 3 | Select a group of six contiguous states that have low access to broadband | broadband, Mississippi | For example, Mississippi (12.3%), Louisiana (11.8%), Arkansas (10.4%), Alabama (10.0%), Oklahoma (9.0%) and Tennessee (8.5%), which all connect. |
| 4 H | Which states have a similar percentage of gas heating to Texas? | fuel, no focus | Washington (37.1%), Virginia (37.0%) and Vermont (36.2%) are the closest to Texas (37.5%). |

## Pattern

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Is there a pattern on the map? Can you describe it? | density, no focus | Yes, clustered. High density in the Northeast (such as New Jersey and Massachusetts), low density in the West and Plains (such as Wyoming and Montana). |
| 2 | is there a pattern here? | broadband, Texas | Yes, clustered across the US. More people lack access in the South (such as Mississippi and Louisiana), and fewer in New England (such as New Hampshire and Vermont) and parts of the West (Oregon and Nevada). Covers all states because counties are not showing. |
| 3 | is there a pattern regarding counties with high populations here? | density, Virginia (counties showing) | Yes, clustered. High density in Northern Virginia (such as Arlington and Alexandria), low density in rural counties (such as Russell and Bath). |
| 4 | is there a difference between urban and rural county regarding fuel usage? | fuel, Georgia (counties showing) | Yes. 25.0% of urban counties in Georgia mainly use gas, compared with 2.8% of rural counties. The rest mainly use electricity. |
| 5 | What are the heating patterns across the Southern US? | fuel, no focus | 12 of the 17 Southern places mainly use electricity, such as Florida (91.2%), South Carolina (71.2%) and Alabama (66.8%). Delaware, the District of Columbia, Maryland, Oklahoma and West Virginia mainly use gas. Says it uses the Census Bureau list of Southern states. |
| 6 H | Can you describe the pattern of population density nationwide? | density, New York | Clustered nationwide: high density in the Northeast, low density in the West and Plains. Covers all states even with New York focused. |

## Outlier

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | What are the outliers? | density, no focus | Any three of New York, North Carolina, Pennsylvania, Virginia and West Virginia as examples. They have low density compared with their neighbors. |
| 2 | Can you find significant outliers to population density | density, Nevada (counties showing) | Storey County, which has low density compared with its neighbors. Uses the counties in Nevada because they are showing. |
| 3 | Are there any outliers in underserved population? | underserved, no focus | Nevada, South Dakota and Wyoming, which are high compared with their neighbors. |
| 4 H | Which states stand out from their neighbors in lacking broadband? | broadband, no focus | New York is high compared with its neighbors, and Georgia is low compared with its neighbors. |

## Legend

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Can you tell me more about the legend? | density, no focus | Describes all seven colors, from pale yellow (less than 108.6) to dark pink (more than 10,970.5), in people per square mile. |
| 2 | What does one dot represent? | fuel, no focus | One dot is 100,000 households. |
| 3 | What does dark purple mean? | underserved, no focus | Dark purple means more than 90% of the population is underserved. |
| 4 | Why is there more orange dots on the east coast? | fuel, no focus | Says orange dots are households using oil heating, then why oil is more common in the Northeast. Labels the reasons as general knowledge. |
| 5 H | How many households is each dot? | fuel, Georgia (counties showing) | One dot is 1,000 households when counties are showing. |

## Shape

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | What is the shape of Wisconsin? | density, no focus | Describes the outline of Wisconsin, such as the Door Peninsula and the lake borders. |
| 2 | what does this State look like? | density, Arizona | Describes the shape of Arizona: roughly square, with a slanted border in the southwest. |
| 3 | Describe the shape of Seattle? | density, Washington | Describes the shape of Seattle. Labeled as general knowledge. |
| 4 H | What's the shape of Alabama? | density, Clay County, Alabama | Describes the shape of Alabama, not Clay County. |

## Spatial Relationships

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | What are the neighboring states of Illinois? | density, no focus | Indiana, Iowa, Kentucky, Missouri and Wisconsin. |
| 2 | what states surround this state | density, Texas | New Mexico, Oklahoma, Arkansas and Louisiana. |
| 3 | what are my neighboring states | density, Illinois | Indiana, Iowa, Kentucky, Missouri and Wisconsin. |
| 4 H | what are florida's neighboring states? | density, Florida | Alabama and Georgia. |
| 5 H | Which states are geographically connected to Wisconsin? | density, no focus | Illinois, Iowa, Michigan and Minnesota. |

## Visualization Knowledge

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | What is a choropleth map? | density, no focus | Explains that a choropleth map shades areas by their value. |
| 2 | What's a choropleth map? | density, Wyoming | Same as above, without mentioning Wyoming. |
| 3 H | What is a dot density map? | fuel, no focus | Explains that each dot stands for a set number of something, so denser dots mean more of it. |

## General Knowledge

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | Is there a relationship between income and population density? | density, Wyoming | Explains the general relationship. Labeled as general knowledge because the map has no income data. |
| 2 H | What is the Capital here? | density, Michigan | Lansing. |
| 3 | what does underserved entail? | underserved, no focus | Says it is the share of people in at least one group covered by the Digital Equity Act: low income, age 60 or older, incarcerated, veterans, people with disabilities, people with a language barrier, racial or ethnic minorities, and rural residents. Does not say it measures who lacks internet access. |
| 4 | Why does Washington use more electricity than gas? | fuel, no focus | Starts from the data (57.0% of Washington households use electricity and 37.1% use gas), then gives likely reasons. Labels the reasons as general knowledge. |
| 5 | why is this? | density, Virginia (counties showing) | Gives likely reasons for the pattern in Virginia. Labeled as general knowledge. |
| 6 H | why do midwestern states use predominantly gas | fuel, Texas | Gives likely reasons for gas use in the Midwest, without switching to Texas. |

## Not Supported

| | Question | Map and focus | Expected answer |
|---|---|---|---|
| 1 | can you create a heat map for the gas heating fuel type layer? | fuel, no focus | Says it cannot create new map layers, and offers what the map can show. |
| 2 | Give me the top 3 and bottom 3 counties by income per capita | density, Virginia | Says the map has no income data, and does not make up a ranking. |
| 3 H | can you the dots bigger? | fuel, no focus | Says it cannot change the dot size. |

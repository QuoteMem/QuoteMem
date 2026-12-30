// A saved choice is an index. Append new figures after the people already on the card.
// crown, when above the usual cut, is the height of the hair above the head joint in metres.
export const ADULTS = Object.freeze([
  { name: "Female_Adult_01", female: true },
  { name: "Female_Adult_11", female: true },
  { name: "Female_Adult_14", female: true },
  { name: "Male_Adult_03", female: false },
  { name: "Male_Adult_12", female: false },
  { name: "Male_Adult_17", female: false },
  { name: "Male_Adult_05", female: false },
  { name: "Business_Female_02", female: true },
  { name: "Male_Adult_04", female: false, crown: 0.26 },
  { name: "Female_Adult_09", female: true },
  { name: "Business_Male_07", female: false },
  { name: "Business_Female_01", female: true },
  { name: "Male_Adult_10", female: false },
  { name: "Female_Adult_15", female: true },
]);
export const AVATARS = Object.freeze([
  ...ADULTS,
  // Left and right forearm lift in radians to rest the palms on each outfit.
  { name: "Female_Child_01", female: true, child: true, lap: [0.05, 0.05] },
  { name: "Male_Child_02", female: false, child: true, lap: [0.115, 0.115] },
  { name: "Female_Child_02", female: true, child: true, lap: [0.29, 0.19] },
  { name: "Male_Child_01", female: false, child: true, lap: [0.105, 0.16] },
]);

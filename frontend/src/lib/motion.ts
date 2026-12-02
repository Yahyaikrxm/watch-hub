export const SPRING_DEFAULT = {
  type: "spring" as const,
  bounce: 0,
  duration: 0.35,
};

export const SPRING_SHEET_FLICK = {
  type: "spring" as const,
  bounce: 0.2,
  duration: 0.35,
};

export const TRANSITION_MODAL = {
  duration: 0.2,
  ease: [0.23, 1, 0.32, 1] as const,
};

export const EASE_OUT_BEZIER = [0.23, 1, 0.32, 1] as const;

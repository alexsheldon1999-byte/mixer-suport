import type { Variants, Transition } from "framer-motion";

export const ease = [0.2, 0.6, 0.2, 1] as const;

export const pageIn: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: { duration: 0.4, ease } },
};

export const listStagger: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.035, delayChildren: 0.05 } },
};

export const rowIn: Variants = {
  hidden: { opacity: 0, y: 8 },
  show: { opacity: 1, y: 0, transition: { duration: 0.32, ease } },
};

export const modalSpring: Transition = { type: "spring", stiffness: 320, damping: 28 };

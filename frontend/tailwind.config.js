/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // grounds & surfaces — cool blue-green bias, real elevation steps
        bg: "#0b0e11",
        surface: "#12181d",
        "surface-2": "#18212a",
        "surface-3": "#1d2833",
        line: "#263039",
        "line-soft": "#1b232b",
        // text
        ink: "#e8eef0",
        muted: "#8195a2",
        faint: "#5a6b78",
        // brand (kept from original identity, used sparingly)
        brand: {
          DEFAULT: "#2dead4",
          strong: "#21d3bd",
          ink: "#052622",
        },
        // semantic — distinct from brand so green isn't the lone accent
        amber: "#fbbf24",
        azure: "#60a5fa",
        coral: "#fb7185",
        success: "#4ade80",
      },
      fontFamily: {
        sans: ['"Geist Variable"', '"Segoe UI"', "system-ui", "sans-serif"],
        mono: ['"Geist Mono Variable"', "ui-monospace", "monospace"],
      },
      fontSize: {
        "2xs": ["11px", { lineHeight: "1.3", letterSpacing: "0.04em" }],
      },
      borderRadius: {
        panel: "14px",
        card: "12px",
        ctl: "9px",
      },
      boxShadow: {
        card: "0 1px 0 0 rgba(255,255,255,.03) inset, 0 18px 50px -28px rgba(0,0,0,.7)",
        pop: "0 24px 70px -20px rgba(0,0,0,.8), 0 0 0 1px rgba(255,255,255,.04)",
        "glow-brand": "0 0 0 1px rgba(45,234,212,.35), 0 10px 40px -12px rgba(45,234,212,.4)",
      },
      keyframes: {
        "fade-up": {
          from: { opacity: "0", transform: "translateY(8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        shimmer: {
          "100%": { transform: "translateX(100%)" },
        },
        aurora: {
          "0%,100%": { transform: "translate(0,0) scale(1)", opacity: ".5" },
          "50%": { transform: "translate(3%,-4%) scale(1.08)", opacity: ".8" },
        },
      },
      animation: {
        "fade-up": "fade-up .4s cubic-bezier(.2,.6,.2,1) both",
        aurora: "aurora 14s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};

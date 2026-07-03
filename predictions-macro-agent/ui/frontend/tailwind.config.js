/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Dark blue/purple/pink cockpit theme.
        base: "#0c0a14",
        panel: "#16131f",
        panel2: "#1e1a2b",
        edge: "#2c2640",
        track: "#2f2947", // activity-bar track
        ink: "#ece8f5",
        inkmono: "#d6cdec",
        dim: "#9d93b5",
        dim2: "#6b6285",
        dim3: "#574d70",
        // Cool accents for chrome + charts (NOT green).
        accent: "#a78bfa", // violet — chrome, selected, chart stroke start, live pulse
        purple: "#a855f7", // chart mid
        accent2: "#f472b6", // pink — gradient end, markers, LLM highlight
        patt: "#c4b5fd", // pattern chip (momentum/reversion)
        // Semantic — reserved meanings.
        bull: "#34d399", // bullish / profit / healthy
        bear: "#f87171", // bearish / loss / error
        warn: "#fbbf24", // stale / warning / dry-run
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ['"IBM Plex Mono"', "ui-monospace", "monospace"],
      },
      boxShadow: {
        panel: "0 12px 32px -16px rgba(0,0,0,0.7)",
        hero: "0 14px 40px -20px rgba(0,0,0,0.8)",
        modal: "0 30px 80px -20px rgba(0,0,0,0.85)",
      },
      keyframes: {
        flashRow: {
          "0%": { backgroundColor: "rgba(167,139,250,0.20)", transform: "translateY(-5px)" },
          "100%": { backgroundColor: "transparent", transform: "translateY(0)" },
        },
        pulseDot: { "0%,100%": { opacity: "1" }, "50%": { opacity: "0.35" } },
        pingRing: {
          "0%": { transform: "scale(1)", opacity: "0.6" },
          "80%,100%": { transform: "scale(2.4)", opacity: "0" },
        },
        livePulse: { "0%,100%": { opacity: "1" }, "50%": { opacity: "0.45" } },
      },
      animation: {
        flashRow: "flashRow 1.15s ease-out",
        pulseDot: "pulseDot 2s ease-in-out infinite",
        pingRing: "pingRing 2.2s ease-out infinite",
        livePulse: "livePulse 1.6s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};

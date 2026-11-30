import { existsSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

function localPreviewFonts(): Plugin {
  const faces = [
    { family: "Oktah Neue", style: "normal", sources: [["oktah-neue.woff2", "100 900"], ["oktah-neue.otf", "400"], ["oktah-neue-ultralight.otf", "200"]] },
    { family: "Oktah Neue", style: "italic", sources: [["oktah-neue-black-italic.otf", "900"]] },
    { family: "Benifas", style: "normal", sources: [["benifas.woff2", "400"], ["benifas.otf", "400"]] },
  ];

  return {
    name: "sentinel-local-preview-fonts",
    apply: "serve",
    transformIndexHtml() {
      const styles = faces.flatMap(({ family, style, sources }) => {
        const source = sources.find(([file]) => existsSync(new URL(`./preview-fonts/${file}`, import.meta.url)));
        if (!source) return [];
        const [file, weight] = source;
        return `@font-face { font-family: "${family}"; src: url("/preview-fonts/${file}"); font-weight: ${weight}; font-style: ${style}; font-display: swap; }`;
      });
      return styles.length ? [{ tag: "style", children: styles.join("\n"), injectTo: "head" }] : [];
    },
  };
}

export default defineConfig({
  plugins: [react(), localPreviewFonts()],
  server: { host: "127.0.0.1", port: 5174, strictPort: true },
});

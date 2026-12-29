// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// @ts-check
import starlight from "@astrojs/starlight";
import { defineConfig } from "astro/config";
import mermaid from "astro-mermaid";
import starlightLinksValidator from "starlight-links-validator";
import starlightLlmsTxt from "starlight-llms-txt";

import { base, releaseVars, repoUrl, site } from "./site-url.mjs";
import { codeThemeDark, codeThemeLight } from "./src/code-themes.mjs";
import remarkBaseLinks from "./src/remark-base-links.mjs";
import remarkDiagramFrames from "./src/remark-diagram-frames.mjs";
import remarkReleaseVars from "./src/remark-release-vars.mjs";
import rehypeTableScroll from "./src/rehype-table-scroll.mjs";

// The agent install page, as the llms.txt description links it: an absolute address, since the file is read away from the site.
const agentInstallUrl = new URL(`${base}getting-started/agent-install/`, site).href;

// Mermaid draws in the site's tokens: ink lines on paper in light, light lines on navy in dark. astro-mermaid
// gives both themes one config, so the colours are CSS variables that follow [data-theme] (theme.css), and
// the labels use the mono at 13px.
const MERMAID_THEME_CSS = [
  ".node rect, .node polygon, .node circle, .node ellipse, .node path, .cluster rect, .actor, .labelBox,",
  "rect.task, .note { fill: var(--sl-color-bg); stroke: var(--sl-color-white); }",
  ".edgePath .path, .flowchart-link, .transition, .messageLine0, .messageLine1, .relation, line, .loopLine",
  "{ stroke: var(--sl-color-white); }",
  ".arrowheadPath, marker path, .arrowhead { fill: var(--sl-color-white); stroke: var(--sl-color-white); }",
  ".nodeLabel, .edgeLabel, .label, text, span { color: var(--sl-color-white); fill: var(--sl-color-white); }",
  ".edgeLabel, .edgeLabel rect, .labelBkg { background-color: var(--sl-color-bg); fill: var(--sl-color-bg); }",
].join(" ");

export default defineConfig({
  site,
  base,
  markdown: {
    remarkPlugins: [[remarkBaseLinks, { base, repoUrl }], [remarkReleaseVars, releaseVars()], remarkDiagramFrames],
    rehypePlugins: [rehypeTableScroll],
  },
  // src/site-link.ts links "repo:<path>" to the repository; site-url.mjs reads release.toml, so
  // components get its result as a constant rather than importing it.
  vite: { define: { __BENCHHAND_REPO_URL__: JSON.stringify(repoUrl) } },
  integrations: [
    // The domain model draws its diagrams in Mermaid.
    // astro-mermaid must come before Starlight. Diagrams keep their natural size and scroll sideways
    // (theme.css) instead of shrinking to the column: useMaxWidth makes Mermaid size the SVG to 100%.
    mermaid({
      autoTheme: true,
      mermaidConfig: {
        flowchart: { useMaxWidth: false },
        state: { useMaxWidth: false },
        themeVariables: { fontFamily: '"IBM Plex Mono", ui-monospace, monospace', fontSize: "13px" },
        themeCSS: MERMAID_THEME_CSS,
      },
    }),
    starlight({
      title: "benchhand",
      description: "An MCP server and CLI that guide an AI coding agent through a hardware design flow, with a design record.",
      logo: { light: "./src/assets/logo-light.svg", dark: "./src/assets/logo-dark.svg", alt: "" },
      // public/favicon.svg, Starlight's default path; it switches colour with prefers-color-scheme.
      favicon: "/favicon.svg",
      customCss: [
        // IBM Plex Mono, latin, in the three weights the theme uses; self-hosted, never from a font CDN.
        "@fontsource/ibm-plex-mono/latin-400.css",
        "@fontsource/ibm-plex-mono/latin-500.css",
        "@fontsource/ibm-plex-mono/latin-600.css",
        "./src/styles/theme.css",
      ],
      // Code blocks are a bordered sheet on the code background, with a mono header strip (theme.css).
      expressiveCode: {
        themes: [codeThemeDark, codeThemeLight],
        styleOverrides: {
          borderRadius: "2px",
          borderColor: "var(--bh-color-border)",
          codeFontFamily: "var(--__sl-font-mono)",
          codeBackground: "var(--bh-code-bg)",
          codeForeground: "var(--bh-code-text)",
          uiFontFamily: "var(--__sl-font-mono)",
          frames: {
            shadowColor: "transparent",
            frameBoxShadowCssValue: "none",
            editorBackground: "var(--bh-code-bg)",
            terminalBackground: "var(--bh-code-bg)",
            editorTabBarBackground: "var(--sl-color-bg)",
            editorActiveTabBackground: "var(--sl-color-bg)",
            editorActiveTabForeground: "var(--sl-color-gray-3)",
            editorActiveTabIndicatorTopColor: "transparent",
            editorActiveTabIndicatorBottomColor: "transparent",
            editorActiveTabBorderColor: "transparent",
            editorTabBarBorderBottomColor: "var(--bh-color-hairline)",
            editorTabBorderRadius: "0",
            terminalTitlebarBackground: "var(--sl-color-bg)",
            terminalTitlebarForeground: "var(--sl-color-gray-3)",
            terminalTitlebarBorderBottomColor: "var(--bh-color-hairline)",
            terminalTitlebarDotsOpacity: "0",
            inlineButtonBorder: "var(--bh-color-border)",
            inlineButtonForeground: "var(--sl-color-gray-3)",
          },
        },
      },
      // A scrolling diagram must be reachable by keyboard: make each Mermaid panel a focusable region.
      head: [
        {
          tag: "script",
          content:
            "document.addEventListener('DOMContentLoaded',()=>{for(const d of document.querySelectorAll('pre.mermaid')){d.tabIndex=0;d.setAttribute('role','region');d.setAttribute('aria-label','Diagram, scrolls sideways');}});",
        },
      ],
      social: [{ icon: "github", label: "GitHub", href: repoUrl }],
      editLink: { baseUrl: `${repoUrl}/edit/main/site/` },
      components: {
        // Resolves the home page's action links against the site base and the repository, and draws the
        // grid, the zone ruler and the title block.
        Hero: "./src/components/Hero.astro",
        // Adds the header's section links before the GitHub icon.
        SocialIcons: "./src/components/SocialIcons.astro",
        // Loads the script that makes sideways-scrolling boxes focusable, labelled regions.
        MarkdownContent: "./src/components/MarkdownContent.astro",
        // Hides the shortcut hint from the button's name, so its label matches its visible text.
        Search: "./src/components/Search.astro",
      },
      plugins: [
        starlightLinksValidator(),
        // /llms.txt, /llms-full.txt and /llms-small.txt come from the built pages, so they carry the same release
        // variables. The description leads with the agent install page, which is what an agent should read first.
        starlightLlmsTxt({
          description: `To install benchhand and start a design project, read the agent install prompt first: ${agentInstallUrl}. benchhand is an MCP server and CLI that guide an AI coding agent through a hardware design flow, with a design record.`,
          promote: ["getting-started/agent-install", "index*"],
          customSets: [
            {
              label: "Agent install prompt",
              paths: ["getting-started/agent-install"],
              description: "the prompt that installs benchhand, registers it with the agent host and starts a project",
            },
          ],
        }),
      ],
      sidebar: [
        { label: "Get started", items: [{ autogenerate: { directory: "getting-started" } }] },
        {
          label: "Guides",
          items: [
            "guides",
            { label: "Tutorials", items: [{ autogenerate: { directory: "guides/tutorials" } }] },
            "guides/migration",
            "guides/writing-cel-rules",
            "guides/testing-rules",
            "guides/installing-providers",
            "guides/writing-a-provider",
            "guides/troubleshooting",
            "guides/backup-and-large-files",
          ],
        },
        {
          label: "Showcases",
          items: [{ autogenerate: { directory: "showcases" } }],
        },
        {
          label: "Concepts",
          items: [
            "concepts",
            { label: "The design process", collapsed: true, items: [{ autogenerate: { directory: "concepts/process" } }] },
            { label: "The record", collapsed: true, items: [{ autogenerate: { directory: "concepts/record" } }] },
            { label: "Policy", collapsed: true, items: [{ autogenerate: { directory: "concepts/policy" } }] },
            { label: "Providers", collapsed: true, items: [{ autogenerate: { directory: "concepts/providers" } }] },
            { label: "Manufacturing", collapsed: true, items: [{ autogenerate: { directory: "concepts/manufacturing" } }] },
            { label: "Clients", collapsed: true, items: [{ autogenerate: { directory: "concepts/clients" } }] },
          ],
        },
        {
          label: "Reference",
          items: [
            { label: "Overview", link: "/reference/" },
            { label: "MCP tools", link: "/reference/mcp-tools/" },
            { label: "CLI", link: "/reference/cli/" },
            { label: "Finding codes", link: "/reference/codes/" },
            { label: "Flow", link: "/reference/contracts/flow/" },
            {
              label: "Contracts",
              collapsed: true,
              items: [
                { label: "Overview", link: "/reference/contracts/" },
                { label: "JSON Schemas", link: "/reference/contracts/schemas/" },
                { label: "Versioning", link: "/reference/contracts/versioning/" },
                { label: "Record migration", link: "/reference/contracts/record-migration/" },
                { label: "Provider protocol", link: "/reference/contracts/provider-protocol/" },
                { label: "Declare a tool", link: "/reference/contracts/tool-descriptor/" },
                { label: "Record documents", collapsed: true, items: [{ autogenerate: { directory: "reference/contracts/record" } }] },
                {
                  label: "Provider, jobs and findings",
                  collapsed: true,
                  items: [
                    { autogenerate: { directory: "reference/contracts/provider" } },
                    { autogenerate: { directory: "reference/contracts/jobs" } },
                    { autogenerate: { directory: "reference/contracts/common" } },
                  ],
                },
              ],
            },
            { label: "Python API", collapsed: true, items: [{ autogenerate: { directory: "reference/python-api" } }] },
          ],
        },
        { label: "Contributing", items: ["contributing"] },
      ],
    }),
  ],
});

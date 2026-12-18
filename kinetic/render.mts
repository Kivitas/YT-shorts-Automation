import { copyFile, mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [engine, manifest, design] = process.argv.slice(2);
const root = path.join(process.env.KINETIC_DATA_DIR!, "projects", "autoshorts", "video");
const chunk = path.join(root, "chunks", "editorial");
await mkdir(chunk, { recursive: true });
await mkdir(path.join(root, "audio"), { recursive: true });
await copyFile(design, path.join(chunk, "main.js"));
await copyFile(path.join(path.dirname(manifest), "narration.wav"), path.join(root, "audio", "narration.wav"));
const input = JSON.parse(await readFile(manifest, "utf8"));
await writeFile(path.join(chunk, "copy.js"), "export const title = " + JSON.stringify(input.title) + ";\n");

const load = (relative: string) => import(pathToFileURL(path.join(engine, relative)).href);
const { renderWithConfig } = await load("engine/src/video/render.ts");
const { chromium } = await load("node_modules/playwright-core/index.mjs");
const browser = chromium.launch({
    executablePath: process.env.AUTOSHORTS_KINETIC_BROWSER,
    headless: true,
    args: ["--disable-dev-shm-usage", "--dns-prefetch-disable"],
}).then(instance => {
  // The vendored harness asks for a font stylesheet. Supply a system font offline.
  const newContext = instance.newContext.bind(instance);
  instance.newContext = async (options) => {
    const context = await newContext(options);
    const newPage = context.newPage.bind(context);
    context.newPage = async () => {
      const page = await newPage();
      await page.route("https://fonts.googleapis.com/**", route => route.fulfill({
        contentType: "text/css",
        body: "@font-face { font-family: AutoShorts; src: local(Arial), local('Liberation Sans'); }",
      }));
      return page;
    };
    return context;
  };
  return instance;
});
Object.assign(globalThis, { __kineticBrowser: browser });
try {
  const rendered = await renderWithConfig(
    "autoshorts",
    { id: "editorial", revision: 1, start: 0 },
    {
      entry: "/chunk/main.js", width: input.width, height: input.height, fps: 30,
      duration: input.duration,
      style: { colors: { background: "#10251f", text: "#fff5df", accent: "#a6dbac" }, font: "AutoShorts", vibe: "neutral" },
      timeline: { segments: input.segments }, assets: [],
    },
    { wavPath: "audio/narration.wav", level: "off" },
    () => {},
  );
  if (rendered.errors.length) throw new Error(rendered.errors.join("\n"));
  await rename(path.join(root, rendered.videoPath), path.join(path.dirname(manifest), "kinetic.mp4"));
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
} finally {
  await browser.then(instance => instance.close()).catch(() => {});
  await rm(path.dirname(root), { recursive: true, force: true });
}

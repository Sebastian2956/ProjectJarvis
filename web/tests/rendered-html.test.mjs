import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";

const templateRoot = new URL("../", import.meta.url);

async function render() {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);

  return worker.fetch(
    new Request("http://localhost/", {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );
}

test("server-renders the Project Jarvis application shell", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") ?? "", /^text\/html\b/i);

  const html = await response.text();
  assert.match(html, /<title>Project Jarvis<\/title>/i);
  assert.match(html, /PROJECT JARVIS/);
  assert.match(html, /Conversation/);
  assert.match(html, /Interaction mode/);
  assert.match(html, />Text</);
  assert.match(html, />Voice</);
  assert.match(html, />Hybrid</);
  assert.match(html, /Pair Jarvis/);
  assert.match(html, /Response model/);
  assert.doesNotMatch(html, /react-loading-skeleton|Your site is taking shape/i);
});

test("removes disposable scaffold assets and metadata", async () => {
  const [page, layout, packageJson, styles, readme, viteConfig] = await Promise.all([
    readFile(new URL("../app/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/layout.tsx", import.meta.url), "utf8"),
    readFile(new URL("../package.json", import.meta.url), "utf8"),
    readFile(new URL("../app/globals.css", import.meta.url), "utf8"),
    readFile(new URL("../README.md", import.meta.url), "utf8"),
    readFile(new URL("../vite.config.ts", import.meta.url), "utf8"),
  ]);

  assert.match(page, /^"use client";/);
  assert.match(page, /PROJECT JARVIS/);
  assert.match(layout, /title:\s*"Project Jarvis"/);
  assert.match(packageJson, /"name": "project-jarvis-web"/);
  assert.doesNotMatch(page, /SkeletonPreview/);
  assert.doesNotMatch(layout, /_sites-preview/);
  assert.doesNotMatch(packageJson, /react-loading-skeleton/);
  assert.match(readme, /^# Project Jarvis Web/m);
  assert.match(viteConfig, /project-jarvis-d1/);
  assert.doesNotMatch(styles, /100vw/);
  assert.match(styles, /\.composer-text\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\) auto;/s);
  assert.match(styles, /\.model-picker\s*\{[^}]*left:\s*12px;[^}]*right:\s*12px;[^}]*width:\s*auto;/s);

  assert.match(page, /if \(isAbortError\(error\)\) throw error;/);
  assert.match(page, /thinking \|\| recordingRef\.current/);
  assert.match(page, /playbackCancelRef\.current\?\.\(\)/);
  assert.match(page, /ref=\{pairingPanelRef\}/);
  assert.match(page, /ref=\{tokenInputRef\}/);

  await assert.rejects(access(new URL("../app/_sites-preview", import.meta.url)));
  await assert.rejects(access(new URL("../public/window.svg", import.meta.url)));
  await assert.rejects(access(new URL("../public/globe.svg", import.meta.url)));
  await assert.rejects(access(new URL("../public/file.svg", import.meta.url)));
  await assert.rejects(access(new URL("public/_sites-preview", templateRoot)));
});

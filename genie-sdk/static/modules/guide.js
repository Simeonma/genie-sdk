import { el } from "./util.js";
import { markdown } from "../views/markdown.js";

const source = document.getElementById("guide-source");
const doc = markdown(source.textContent);
const examples = location.pathname === "/examples/";
const nav = document.querySelector("nav");
const topics = [];
for (const link of document.querySelectorAll("header a")) {
  if (link.pathname === location.pathname) link.setAttribute("aria-current", "page");
}

function sectionId(title) {
  return "section-" + (title.match(/^\d+(?:\.\d+)*/)?.[0] || title.toLowerCase())
    .replace(/[^a-z0-9]+/gi, "-");
}

let current;
const sections = [];
function isPython(block) {
  return block.querySelector(".md-codelang").textContent === "python";
}
for (const part of [...doc.children]) {
  if (part.classList.contains("md-h")) {
    const title = part.textContent;
    current = el("section");
    current.id = sectionId(title);
    current.append(part);
    sections.push(current);
  } else {
    current.append(part);
  }
}
doc.replaceChildren();
if (examples) {
  doc.append(el("h1", "md-h md-h1", "Python examples"),
    el("p", "md-p", "Some snippets continue an earlier step. Check the linked section before running code in Studio."));
}
for (const section of sections) {
  const title = section.firstElementChild.textContent;
  if (examples) {
    const blocks = [...section.querySelectorAll(".md-codeblock")].filter(isPython);
    if (!blocks.length) continue;
    const context = el("a", "guide-context", "Read in manual");
    context.href = "/manual/#" + section.id;
    section.replaceChildren(el("h2", "md-h md-h2", title), context, ...blocks);
  }
  doc.append(section);
  if (!section.querySelector("h1")) {
    const link = el("a", section.querySelector("h2") ? "chapter" : "", title);
    link.href = "#" + section.id;
    topics.push({ link, content: section.textContent.toLowerCase() });
    nav.append(link);
  }
}
const empty = el("p", null, "No matching topics.");
empty.hidden = true;
nav.append(empty);
const search = document.querySelector("input");
search.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.isComposing) nav.querySelector("a:not([hidden])")?.click();
});
search.addEventListener("input", () => {
  const value = search.value.trim().toLowerCase();
  for (const { link, content } of topics) link.hidden = !content.includes(value);
  empty.hidden = topics.some((t) => !t.link.hidden);
});

for (const block of doc.querySelectorAll(".md-codeblock")) {
  if (!isPython(block)) continue;
  const pre = block.querySelector("pre");
  const copy = el("button", "mini", "Copy code");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(pre.textContent);
      copy.textContent = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(pre);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      copy.textContent = "Selected · Ctrl+C";
    }
    setTimeout(() => { copy.textContent = "Copy code"; }, 2000);
  });
  block.querySelector(".md-codebanner").append(copy);
}

source.replaceWith(doc);
const main = document.querySelector("main");
let pinnedTop;
function selectTopic() {
  for (const { link } of topics) {
    if (link.hash === location.hash) {
      link.setAttribute("aria-current", "location");
      link.scrollIntoView({block: "nearest"});
    } else link.removeAttribute("aria-current");
  }
  const section = document.getElementById(location.hash.slice(1));
  section?.scrollIntoView();
  pinnedTop = section ? main.scrollTop : null;
}
// Reflow can move the selected section by several pages. Never pull a reader
// back to it once they have scrolled away.
window.addEventListener("resize", () => {
  if (pinnedTop !== null && main.scrollTop === pinnedTop) selectTopic();
});
window.addEventListener("hashchange", selectTopic);
selectTopic();

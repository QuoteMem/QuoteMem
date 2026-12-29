// The site metadata and documented install commands use this package's version.
// check_package.mjs checks the examples for npm test and CI.
import fs from 'node:fs';
import path from 'node:path';

const INSTALL = /\bquotemem(?:\[[a-z,]+\])?(?:==|@|-)/;
const MENTION = new RegExp(
  String.raw`(?:${INSTALL.source}|"softwareVersion"\s*:\s*")(\d+\.\d+\.\d+)(?!\d)`, 'g',
);
// Release history names earlier versions on purpose.
const HISTORY = new Set(['CHANGELOG.md']);

/** The release numbers in a text, with line numbers. */
export function versionMentions(text) {
  const out = [];
  for (const [index, line] of text.split('\n').entries()) {
    for (const match of line.matchAll(MENTION)) out.push({ line: index + 1, version: match[1] });
  }
  return out;
}

/** User guides, integration examples, skills, site pages and desktop instructions. */
export function docFiles(root) {
  const files = [];
  const walk = (dir, pattern) => {
    let entries = [];
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const entry of entries) {
      if (entry.name === 'node_modules' || entry.name.startsWith('.')) continue;
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(file, pattern);
      else if (entry.isFile() && pattern.test(entry.name) && !HISTORY.has(entry.name)) {
        files.push(file);
      }
    }
  };
  for (const dir of ['integrations', 'examples', 'skills']) walk(path.join(root, dir), /\.mdc?$/);
  walk(path.join(root, 'site'), /\.html$/);
  walk(path.join(root, 'packaging'), /^README\.txt$/);
  for (const name of fs.readdirSync(path.join(root, 'docs')).filter((n) => n.endsWith('.md'))) {
    if (!HISTORY.has(name)) files.push(path.join(root, 'docs', name));
  }
  files.push(path.join(root, 'README.md'));
  return files.filter((file) => fs.existsSync(file)).sort();
}

/** Report each mention of a different release. */
export function docVersionProblems(root, version) {
  const problems = [];
  for (const file of docFiles(root)) {
    for (const mention of versionMentions(fs.readFileSync(file, 'utf8'))) {
      if (mention.version !== version) {
        // The path as the repository names it, with `/` on every system.
        const where = `${path.relative(root, file).split(path.sep).join('/')}:${mention.line}`;
        problems.push(`${where} names quotemem ${mention.version}, not ${version}`);
      }
    }
  }
  return problems;
}

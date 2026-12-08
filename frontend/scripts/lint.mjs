// typescript-eslint 8 refuses to load at all when it finds TypeScript 7 on disk: it declares support up to 6.1 and
// throws from its own module body (#2408). The build still type-checks with TypeScript 7 - `tsc -b` is the compiler,
// and it stays the only thing that decides whether the code compiles. The linter only needs a compiler API to read
// syntax, so it is given the TypeScript 6 API it supports (installed beside 7 as `typescript6`).
import Module from 'node:module';

const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  if (request === 'typescript') return resolve.call(this, 'typescript6', ...rest);
  return resolve.call(this, request, ...rest);
};

const { ESLint } = await import('eslint');
const eslint = new ESLint({ cwd: process.cwd() });
const args = process.argv.slice(2);
const asJson = args.includes('--json');
const files = args.filter((a) => a !== '--json');
const results = await eslint.lintFiles(files.length ? files : ['src']);
const formatter = await eslint.loadFormatter(asJson ? 'json' : 'stylish');
const output = await formatter.format(results);
if (output) process.stdout.write(output);
const errors = results.reduce((n, r) => n + r.errorCount, 0);
const warnings = results.reduce((n, r) => n + r.warningCount, 0);
process.stderr.write(`eslint: ${results.length} files, ${errors} errors, ${warnings} warnings\n`);
process.exitCode = errors > 0 ? 1 : 0;

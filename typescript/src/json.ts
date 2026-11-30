/**
 * JSON parsing that keeps integers above 2^53 exact.
 *
 * `JSON.parse` reads every number as a double, so an id such as
 * `808836530722177024` would come back rounded. The IR marks such fields
 * (`large_integer`), and the generated endpoint table lists their paths per
 * operation. For an operation with any, the raw text is scanned once with a
 * path-aware tokenizer and each integer at one of those paths is quoted, so it
 * parses as its exact decimal text. Nothing else in the payload changes.
 */

interface PathNode {
  readonly children: Map<string, PathNode>;
  wild: PathNode | undefined;
  terminal: boolean;
}

function node(): PathNode {
  return { children: new Map(), wild: undefined, terminal: false };
}

/** A trie of paths; `"*"` matches any map key or array index. */
function trie(paths: readonly (readonly string[])[]): PathNode {
  const root = node();
  for (const path of paths) {
    let at = root;
    for (const segment of path) {
      if (segment === "*") {
        at.wild ??= node();
        at = at.wild;
      } else {
        let next = at.children.get(segment);
        if (next === undefined) {
          next = node();
          at.children.set(segment, next);
        }
        at = next;
      }
    }
    at.terminal = true;
  }
  return root;
}

interface Frame {
  readonly array: boolean;
  /** Trie nodes matching this container's own path. */
  readonly nodes: PathNode[];
  key: string | undefined;
  expectKey: boolean;
}

/**
 * One token after optional whitespace: a string, a number, a structural
 * character, or a literal. Strings use the unrolled form so long ones stay
 * linear.
 */
const TOKEN =
  /[ \t\n\r]*(?:("[^"\\]*(?:\\.[^"\\]*)*")|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|([{}[\]:,])|(true|false|null))/y;
const INTEGER = /^-?\d+$/;

function childNodes(frame: Frame | undefined, root: PathNode): PathNode[] {
  if (frame === undefined) {
    return [root];
  }
  const out: PathNode[] = [];
  for (const parent of frame.nodes) {
    if (!frame.array && frame.key !== undefined) {
      const named = parent.children.get(frame.key);
      if (named) out.push(named);
    }
    if (parent.wild) out.push(parent.wild);
  }
  return out;
}

/**
 * Parse `text`, keeping each integer at one of `paths` as its decimal text.
 * Malformed input falls through to `JSON.parse`, which throws.
 */
export function parseJson(text: string, paths?: readonly (readonly string[])[]): unknown {
  if (paths === undefined || paths.length === 0) {
    return JSON.parse(text);
  }
  const root = trie(paths);
  const stack: Frame[] = [];
  const parts: string[] = [];
  let copied = 0;
  TOKEN.lastIndex = 0;
  while (TOKEN.lastIndex < text.length) {
    const start = TOKEN.lastIndex;
    const match = TOKEN.exec(text);
    if (match === null) {
      // Trailing whitespace or malformed input; JSON.parse decides.
      TOKEN.lastIndex = start;
      break;
    }
    const top = stack[stack.length - 1];
    const [, str, num, punct] = match;
    if (punct !== undefined) {
      if (punct === "{" || punct === "[") {
        stack.push({
          array: punct === "[",
          nodes: childNodes(top, root),
          key: undefined,
          expectKey: punct === "{",
        });
      } else if (punct === "}" || punct === "]") {
        stack.pop();
      } else if (punct === "," && top !== undefined && !top.array) {
        top.expectKey = true;
      }
      continue;
    }
    if (str !== undefined && top !== undefined && !top.array && top.expectKey) {
      top.key = str.includes("\\") ? (JSON.parse(str) as string) : str.slice(1, -1);
      top.expectKey = false;
      continue;
    }
    if (num !== undefined && INTEGER.test(num) && childNodes(top, root).some((n) => n.terminal)) {
      const numStart = TOKEN.lastIndex - num.length;
      parts.push(text.slice(copied, numStart), `"${num}"`);
      copied = TOKEN.lastIndex;
    }
  }
  if (copied === 0) {
    return JSON.parse(text);
  }
  parts.push(text.slice(copied));
  return JSON.parse(parts.join(""));
}

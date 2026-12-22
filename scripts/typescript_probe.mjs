import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const { Anonymizer, ProcessingMode } = await import(pathToFileURL(process.argv[2]).href);
const cases = JSON.parse(readFileSync(0, "utf8"));
const results = cases.map(({ id, text, mode }) => {
  try {
    const result = new Anonymizer(ProcessingMode[mode], "redact").process(text);
    const spans = result.detections.map(({ detection: d, action }) => {
      // The published JS port reports UTF-16 source offsets.
      if (!Number.isInteger(d.start) || !Number.isInteger(d.end) ||
          d.start < 0 || d.end > text.length || d.start >= d.end ||
          text.slice(d.start, d.end) !== d.text) throw Error("invalid JS source span");
      return [d.label, Array.from(text.slice(0, d.start)).length,
        Array.from(text.slice(0, d.end)).length, action];
    });
    return { id, text: result.text, spans };
  } catch {
    return { id, error: "probe_failed" };
  }
});
process.stdout.write(JSON.stringify(results));

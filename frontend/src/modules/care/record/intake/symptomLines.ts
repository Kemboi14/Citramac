/** Section 2: the describe box lists each ticked symptom as "Symptom: " for the
 * clinician to complete. A newly ticked symptom adds its line; an unticked one
 * removes its line only while nothing has been written after it. Nothing typed
 * is ever removed or reworded. */
export function symptomLines(text: string, before: string[], after: string[]): string {
  const lines = text.split("\n");
  const heading = (symptom: string) => `${symptom}:`;
  const removed = before.filter((symptom) => !after.includes(symptom));
  const kept = lines.filter((line) => !removed.some((symptom) => line.trim() === heading(symptom)));
  const added = after.filter(
    (symptom) => !kept.some((line) => line.trimStart().startsWith(heading(symptom))),
  );
  const body = kept.join("\n").replace(/\s+$/, "");
  if (!added.length) return body === text.replace(/\s+$/, "") ? text : body;
  const newLines = added.map((symptom) => `${heading(symptom)} `).join("\n");
  return body ? `${body}\n${newLines}` : newLines;
}

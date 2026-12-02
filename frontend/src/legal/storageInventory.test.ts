import { describe, expect, it } from "vitest";
import { STORAGE_INVENTORY } from "./storageInventory";

// Every source file, as text, so the test sees each storage key the app uses.
const sources = import.meta.glob(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const KEY_LITERAL = /"((?:citramac\.|psy-pref:)[A-Za-z0-9.:-]*)"|`(psy-pref:)\$\{/g;

describe("storage inventory", () => {
  it("lists every browser-storage key the app writes", () => {
    const listed = STORAGE_INVENTORY.map((item) => item.name).join(" ");
    const used = new Set<string>();
    for (const text of Object.values(sources)) {
      for (const match of text.matchAll(KEY_LITERAL)) used.add(match[1] ?? match[2]);
    }
    // Keys that are only ever removed (cleanup of older versions) need no entry.
    const removedOnly = new Set(["citramac.theme", "citramac.selectedPatient"]);
    const missing = [...used].filter((key) => !removedOnly.has(key) && !listed.includes(key));
    expect(missing).toEqual([]);
  });

  it("describes every entry fully", () => {
    for (const item of STORAGE_INVENTORY) {
      expect(item.purpose.length).toBeGreaterThan(10);
      expect(item.duration.length).toBeGreaterThan(5);
    }
  });
});

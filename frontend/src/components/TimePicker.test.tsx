import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { TimePicker, formatTime12 } from "./TimePicker";

function Harness() {
  const [value, setValue] = useState("");
  return (
    <>
      <TimePicker value={value} onChange={setValue} aria-label="Time" />
      <output>{value}</output>
    </>
  );
}

describe("TimePicker", () => {
  it("formats 24-hour values for display", () => {
    expect(formatTime12("14:05")).toBe("2:05 PM");
    expect(formatTime12("00:30")).toBe("12:30 AM");
    expect(formatTime12("")).toBe("");
  });

  it("builds a 24-hour value from hour, minute and AM/PM", () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Time: not set" }));
    fireEvent.click(screen.getByRole("option", { name: "2" }));
    fireEvent.click(screen.getByRole("option", { name: "15" }));
    fireEvent.click(screen.getByRole("option", { name: "PM" }));
    expect(screen.getByRole("status")).toHaveTextContent("14:15");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Time: 2:15 PM" })).toBeInTheDocument();
  });
});

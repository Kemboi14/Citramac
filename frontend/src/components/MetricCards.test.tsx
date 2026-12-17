import { render } from "@testing-library/react";
import { Users } from "lucide-react";
import { describe, expect, it } from "vitest";
import { MetricTile } from "./MetricTile";
import { StatCard } from "./StatCard";
import { DonutChart } from "./charts/DonutChart";

function expectTextBefore(container: HTMLElement, first: string, second: string) {
  const content = container.textContent ?? "";
  expect(content.indexOf(first)).toBeGreaterThanOrEqual(0);
  expect(content.indexOf(first)).toBeLessThan(content.indexOf(second));
}

describe("dashboard metric cards", () => {
  it("shows a MetricTile label before its value", () => {
    const { container } = render(<MetricTile label="Assigned clients" value={7} />);

    expectTextBefore(container, "Assigned clients", "7");
  });

  it("shows a StatCard label before its value", () => {
    const { container } = render(<StatCard icon={Users} label="Active users" value={12} />);

    expectTextBefore(container, "Active users", "12");
  });

  it("shows a donut chart center label before its total", () => {
    const { container } = render(
      <DonutChart centerLabel="Organizations" data={[{ label: "Active", value: 3 }]} />,
    );

    expectTextBefore(container, "Organizations", "3");
  });
});

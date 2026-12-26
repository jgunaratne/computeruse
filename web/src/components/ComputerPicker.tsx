import type { Backend } from "../types";
import { Picker, type PickerGroup, type PickerItem } from "./Picker";

const ICONS: Record<string, string> = {
  browser: "compass",
  desktop: "monitor",
  simulated: "square-dashed",
  remote: "link",
  docker: "layers",
  mac: "monitor",
  vm: "layers",
  terminal: "text-cursor",
  android: "rectangle-vertical",
};
export const computerIcon = (id: string) => ICONS[id.split(":", 1)[0]] ?? "monitor";

const ALL = "";

/** Chooses one of the computers: your own machines first, and why the others can't be used. */
export function ComputerPicker({ value, onChange, backends, all, ...rest }: {
  value: string;
  onChange: (id: string) => void;
  backends: Backend[];
  /** As a filter: offers "All computers" (an empty value), and also those that are off right now. */
  all?: boolean;
  id?: string;
  label?: string;
  title?: string;
  disabled?: boolean;
  className?: string;
}) {
  const item = (b: Backend): PickerItem => ({
    value: b.id,
    label: b.label,
    icon: computerIcon(b.id),
    detail: b.available || all ? (all ? undefined : b.description) : (b.reason ?? "Not available"),
    disabled: !all && !b.available,
  });
  const usable = backends.filter((b) => all || b.available);
  const groups: PickerGroup[] = [
    { items: all ? [{ value: ALL, label: "All computers" }] : [] },
    { label: "Your machines", items: usable.filter((b) => b.id.includes(":")).map(item) },
    { label: "On the server", items: usable.filter((b) => !b.id.includes(":")).map(item) },
    { label: "Not available right now", items: all ? [] : backends.filter((b) => !b.available).map(item) },
  ];
  if (value && !backends.some((b) => b.id === value)) groups[3].items.unshift({ value, label: value, detail: "Not set up on this server any more", icon: computerIcon(value), disabled: true });
  return <Picker value={value} onChange={onChange} groups={groups} {...rest} />;
}

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  disabled?: boolean;
}

export function Select({
  value,
  options,
  onChange,
  placeholder = "请选择",
  disabled = false,
  className = "",
  size = "md",
  ariaLabel,
  title,
  align = "left",
}: {
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  size?: "sm" | "md";
  ariaLabel?: string;
  title?: string;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const [highlighted, setHighlighted] = useState(-1);
  const rootRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listboxId = useId();

  const selectedIndex = useMemo(
    () => options.findIndex((item) => item.value === value),
    [options, value],
  );
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;

  useEffect(() => {
    if (!open) return;
    setHighlighted(selectedIndex >= 0 ? selectedIndex : 0);

    function handlePointerDown(event: PointerEvent) {
      if (rootRef.current && event.target instanceof Node && !rootRef.current.contains(event.target)) {
        setOpen(false);
      }
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open, selectedIndex]);

  useEffect(() => {
    if (!open || highlighted < 0) return;
    const node = listRef.current?.querySelector<HTMLElement>(`[data-option-index="${highlighted}"]`);
    node?.scrollIntoView({ block: "nearest" });
  }, [open, highlighted]);

  function choose(option: SelectOption) {
    if (option.disabled) return;
    setOpen(false);
    if (option.value !== value) onChange(option.value);
  }

  function handleTriggerKeyDown(event: React.KeyboardEvent<HTMLButtonElement>) {
    if (disabled) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
      } else if (highlighted >= 0 && options[highlighted]) {
        choose(options[highlighted]);
      }
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      setHighlighted((prev) => {
        for (let step = 1; step <= options.length; step += 1) {
          const idx = (prev + step) % options.length;
          if (!options[idx]?.disabled) return idx;
        }
        return prev;
      });
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      setHighlighted((prev) => {
        for (let step = 1; step <= options.length; step += 1) {
          const idx = (prev - step + options.length) % options.length;
          if (!options[idx]?.disabled) return idx;
        }
        return prev;
      });
      return;
    }
    if (event.key === "Home" && open) {
      event.preventDefault();
      const first = options.findIndex((item) => !item.disabled);
      if (first >= 0) setHighlighted(first);
      return;
    }
    if (event.key === "End" && open) {
      event.preventDefault();
      for (let i = options.length - 1; i >= 0; i -= 1) {
        if (!options[i].disabled) {
          setHighlighted(i);
          break;
        }
      }
    }
  }

  return (
    <div
      ref={rootRef}
      className={`custom-select ${size} ${open ? "is-open" : ""} ${disabled ? "is-disabled" : ""} ${className}`.trim()}
    >
      <button
        type="button"
        className="custom-select-trigger"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-label={ariaLabel}
        title={title || selected?.label}
        onClick={() => !disabled && setOpen((prev) => !prev)}
        onKeyDown={handleTriggerKeyDown}
      >
        <span className={`custom-select-value ${selected ? "" : "is-placeholder"}`}>
          {selected ? selected.label : placeholder}
        </span>
        <ChevronDown size={15} className="custom-select-chevron" />
      </button>

      {open && (
        <div
          ref={listRef}
          id={listboxId}
          role="listbox"
          aria-label={ariaLabel}
          className={`custom-select-menu align-${align}`}
        >
          {options.length ? (
            options.map((option, index) => {
              const isSelected = option.value === value;
              const isHighlighted = index === highlighted;
              return (
                <button
                  key={`${option.value}-${index}`}
                  type="button"
                  role="option"
                  data-option-index={index}
                  aria-selected={isSelected}
                  disabled={option.disabled}
                  className={`custom-select-option ${isSelected ? "is-selected" : ""} ${isHighlighted ? "is-highlighted" : ""}`}
                  onMouseEnter={() => setHighlighted(index)}
                  onClick={() => choose(option)}
                >
                  <span className="custom-select-option-copy">
                    <span className="custom-select-option-label">{option.label}</span>
                    {option.description && (
                      <span className="custom-select-option-desc">{option.description}</span>
                    )}
                  </span>
                  {isSelected && <Check size={15} className="custom-select-check" />}
                </button>
              );
            })
          ) : (
            <div className="custom-select-empty">{placeholder}</div>
          )}
        </div>
      )}
    </div>
  );
}

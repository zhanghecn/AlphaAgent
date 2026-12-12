import { useEffect, type ReactNode } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/**
 * Minimal modal primitive.
 *
 * Reuses the hand-written overlay pattern (fixed inset-0 + centered + ESC +
 * click-outside-to-close + stopPropagation) that AddToGroupDialog used, so
 * every portfolio dialog shares one focus/escape/click-out behavior without
 * pulling in radix-dialog. Uses design-system tokens (bg-card, shadow-card-
 * hover) and adapts to dark mode. 不带进出动画(全站零动效约定)。
 */
interface ModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
  className?: string;
  ariaLabel?: string;
  /** 默认点击遮罩关闭；需要连续操作的弹窗可关闭该行为，仍保留关闭键与 ESC。 */
  closeOnOutsideClick?: boolean;
}

function Modal({
  open,
  onOpenChange,
  children,
  className,
  ariaLabel,
  closeOnOutsideClick = true,
}: ModalProps) {
  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onOpenChange(false);
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [open, onOpenChange]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 p-4 backdrop-blur-sm"
      onClick={() => {
        if (closeOnOutsideClick) onOpenChange(false);
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel}
        className={cn(
          "w-full max-w-lg rounded-xl border bg-card text-card-foreground shadow-card-hover",
          className,
        )}
        onClick={(event) => event.stopPropagation()}
      >
        {children}
      </div>
    </div>
  );
}

function ModalHeader({
  title,
  onClose,
  actions,
  className,
}: {
  title: ReactNode;
  onClose?: () => void;
  /** 标题右侧、关闭键左侧的操作区(如前后翻日) */
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex items-center gap-2 border-b px-5 py-3", className)}>
      <h2 className="font-display text-base font-semibold tracking-tight">{title}</h2>
      {actions ? <div className="ml-auto flex items-center gap-1">{actions}</div> : null}
      {onClose && (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className={cn("h-8 w-8", !actions && "ml-auto")}
          aria-label="关闭"
          title="关闭"
          onClick={onClose}
        >
          <X className="h-4 w-4" />
        </Button>
      )}
    </div>
  );
}

function ModalBody({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("px-5 py-4", className)}>{children}</div>;
}

function ModalFooter({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("flex items-center justify-end gap-2 border-t px-5 py-3", className)}>
      {children}
    </div>
  );
}

export { Modal, ModalHeader, ModalBody, ModalFooter };

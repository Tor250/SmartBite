"use client";

import { type ReactNode, useEffect, useRef } from "react";

type Props = { children: ReactNode; onClose: () => void };

export default function AccountDialog({ children, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement | null>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const restorePending = useRef(false);
  const active = useRef(false);
  const closing = useRef(false);
  const closeCallback = useRef(onClose);
  closeCallback.current = onClose;

  function restoreFocus() {
    if (!restorePending.current) return;
    restorePending.current = false;
    const target = previousFocus.current;
    previousFocus.current = null;
    const fallback = document.getElementById("workspace-main");
    const destination = target?.isConnected ? target : fallback;
    if (destination?.isConnected && typeof destination.focus === "function") destination.focus();
  }

  function closeDialog() {
    if (!active.current || closing.current) return;
    closing.current = true;
    if (dialog.current?.open) dialog.current.close();
    restoreFocus();
    closeCallback.current();
  }

  useEffect(() => {
    active.current = true;
    closing.current = false;
    previousFocus.current = document.activeElement as HTMLElement | null;
    restorePending.current = true;
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    return () => {
      active.current = false;
      closing.current = true;
      if (element?.open) element.close();
      restoreFocus();
    };
  }, []);

  return <dialog ref={dialog} className="account-modal account-dialog" aria-modal="true"
    aria-labelledby="account-title" tabIndex={-1}
    onCancel={(event) => { event.preventDefault(); closeDialog(); }}
    onClose={() => { if (!dialog.current?.open) closeDialog(); }}
    onMouseDown={(event) => {
      if (event.target !== event.currentTarget) return;
      const bounds = event.currentTarget.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right
        || event.clientY < bounds.top || event.clientY > bounds.bottom) closeDialog();
    }}>
    <button className="modal-close" type="button" onClick={closeDialog}
      aria-label="Закрыть окно аккаунта">×</button>
    {children}
  </dialog>;
}

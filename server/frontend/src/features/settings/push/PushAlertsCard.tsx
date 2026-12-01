import { useEffect, useState } from "react";
import { SectionCard } from "@/components/layout/SectionCard";
import { Button } from "@/components/ui/button";
import { LoadingState } from "@/components/ui/feedback";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { disablePush, enablePush, readPushStatus, sendTestPush, type PushStatus } from "@/services/push/pushClient";
import { pushBlockedText, pushErrorCode, pushText } from "./pushLabels";

type Busy = "enable" | "disable" | "test" | null;
type Note = { tone: "info" | "error"; text: string } | null;
const unsupported: PushStatus = { support: "unsupported", permission: "default", subscribed: false };

/**
 * 설정 › 알림 설정 › 푸시 알림(contracts/push-alerts.md "화면" 절): 이 기기 한 대의 켜기·끄기와 시험 알림. 계정 누구나 쓴다.
 * 상태는 브라우저(권한·구독)에서 읽는다. 켤 수 없는 까닭(https 아님·iOS 설치 필요·지원 안 함·차단)은 스위치를 잠그고 문구로 보인다.
 * 권한 요청은 스위치를 누른 동작 안에서만 한다. 실패는 코드와 함께 보이고 스위치는 실제 상태로 돌아간다.
 */
export const PushAlertsCard = () => {
  const [status, setStatus] = useState<PushStatus | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [note, setNote] = useState<Note>(null);
  useEffect(() => {
    let alive = true;
    readPushStatus().then((next) => { if (alive) setStatus(next); }, () => { if (alive) setStatus(unsupported); });
    return () => { alive = false; };
  }, []);

  const toggle = async (on: boolean) => {
    setBusy(on ? "enable" : "disable");
    setNote(null);
    try {
      setStatus(await (on ? enablePush() : disablePush()));
      setNote({ tone: "info", text: on ? pushText.enabled : pushText.disabled });
    } catch (error) {
      setNote({ tone: "error", text: `${on ? pushText.enableFailed : pushText.disableFailed} · ${pushErrorCode(error)}` });
      setStatus(await readPushStatus().catch(() => unsupported));
    } finally {
      setBusy(null);
    }
  };
  const test = async () => {
    setBusy("test");
    setNote(null);
    try {
      const result = await sendTestPush();
      setNote(result.status === "sent" ? { tone: "info", text: pushText.testSent } : { tone: "error", text: `${pushText.testFailed} · ${result.errorCode ?? "request_failed"}` });
      if (result.errorCode === "push_subscription_gone") setStatus(await readPushStatus().catch(() => unsupported));
    } catch (error) {
      setNote({ tone: "error", text: `${pushText.testFailed} · ${pushErrorCode(error)}` });
    } finally {
      setBusy(null);
    }
  };

  let body;
  if (!status) body = <LoadingState>{pushText.loading}</LoadingState>;
  else {
    const blocked = pushBlockedText(status);
    const progress = busy === "enable" ? pushText.enabling : busy === "disable" ? pushText.disabling : busy === "test" ? pushText.testing : null;
    body = (
      <div className="grid gap-3">
        <div className="flex items-center gap-3">
          <Switch id="push-alerts-switch" checked={status.subscribed} disabled={busy !== null || blocked !== null} onCheckedChange={(on) => void toggle(on)} />
          <Label htmlFor="push-alerts-switch">{pushText.switchLabel}</Label>
        </div>
        <p className="text-sm text-muted-foreground">{blocked ?? pushText.description}</p>
        {status.subscribed && (
          <div>
            <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => void test()}>{pushText.testButton}</Button>
          </div>
        )}
        <p role="status" className={note?.tone === "error" ? "text-sm text-destructive" : "text-sm text-muted-foreground"}>{progress ?? note?.text ?? ""}</p>
      </div>
    );
  }
  return <SectionCard title={pushText.cardTitle}>{body}</SectionCard>;
};

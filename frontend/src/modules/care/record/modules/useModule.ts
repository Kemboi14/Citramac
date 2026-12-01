import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "../../../../auth/useAuth";
import { errorText } from "../../triage/helpers";

/** Shared load/act plumbing for the record modules: reload after every
 * successful write, show the server's message on failure.
 *
 * Data is kept with the client it was loaded for and shown only while that
 * client is on screen, so a slow reply for the previous client never appears
 * in this one's record. One write runs at a time: a double click on Sign or
 * Record sends one request. */
export function useModule<T>(
  patientId: string,
  fetcher: (token: string, id: string) => Promise<T>,
) {
  const { accessToken } = useAuth();
  const [loaded, setLoaded] = useState<{ patientId: string; data: T } | null>(null);
  const [failed, setFailed] = useState<{ patientId: string; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  const load = useCallback(() => {
    if (!accessToken) return;
    fetcher(accessToken, patientId)
      .then((data) => setLoaded({ patientId, data }))
      .catch((e) => setFailed({ patientId, message: errorText(e, "Couldn't load.") }));
  }, [accessToken, patientId, fetcher]);
  useEffect(load, [load]);

  async function act(work: (token: string) => Promise<unknown>) {
    if (!accessToken || inFlight.current) return false;
    inFlight.current = true;
    setBusy(true);
    setFailed(null);
    try {
      await work(accessToken);
      load();
      return true;
    } catch (e) {
      setFailed({ patientId, message: errorText(e, "Couldn't save.") });
      return false;
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const data = loaded?.patientId === patientId ? loaded.data : null;
  const error = failed?.patientId === patientId ? failed.message : null;
  return { data, error, act, busy, token: accessToken };
}

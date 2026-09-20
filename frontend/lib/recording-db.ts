const DB_NAME = "expression-coach-recordings";
const DB_VERSION = 1;
const CHUNKS = "chunks";
const MANIFESTS = "manifests";

export type RecordingManifest = {
  sessionId: string;
  practiceId: string;
  recordingId?: string;
  mimeType: string;
  durationSeconds: number;
  retainAudio: boolean;
  volumeFrames: number[];
  completedAt: string;
};

type StoredChunk = { id: string; sessionId: string; sequence: number; blob: Blob };

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(CHUNKS)) {
        const store = db.createObjectStore(CHUNKS, { keyPath: "id" });
        store.createIndex("sessionId", "sessionId", { unique: false });
      }
      if (!db.objectStoreNames.contains(MANIFESTS)) {
        db.createObjectStore(MANIFESTS, { keyPath: "sessionId" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

export async function storeChunk(sessionId: string, sequence: number, blob: Blob): Promise<void> {
  const db = await openDb();
  const tx = db.transaction(CHUNKS, "readwrite");
  tx.objectStore(CHUNKS).put({ id: `${sessionId}:${sequence}`, sessionId, sequence, blob });
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

export async function saveManifest(manifest: RecordingManifest): Promise<void> {
  const db = await openDb();
  const tx = db.transaction(MANIFESTS, "readwrite");
  tx.objectStore(MANIFESTS).put(manifest);
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

export async function latestManifest(): Promise<RecordingManifest | null> {
  const db = await openDb();
  const manifests = await requestResult(db.transaction(MANIFESTS).objectStore(MANIFESTS).getAll());
  db.close();
  return (manifests as RecordingManifest[]).sort((a, b) => b.completedAt.localeCompare(a.completedAt))[0] ?? null;
}

export async function rebuildBlob(sessionId: string, mimeType: string): Promise<Blob> {
  const db = await openDb();
  const index = db.transaction(CHUNKS).objectStore(CHUNKS).index("sessionId");
  const chunks = (await requestResult(index.getAll(sessionId))) as StoredChunk[];
  db.close();
  chunks.sort((a, b) => a.sequence - b.sequence);
  return new Blob(chunks.map((item) => item.blob), { type: mimeType });
}

export async function clearSession(sessionId: string): Promise<void> {
  const db = await openDb();
  const tx = db.transaction([CHUNKS, MANIFESTS], "readwrite");
  const index = tx.objectStore(CHUNKS).index("sessionId");
  const keys = await requestResult(index.getAllKeys(sessionId));
  for (const key of keys) tx.objectStore(CHUNKS).delete(key);
  tx.objectStore(MANIFESTS).delete(sessionId);
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

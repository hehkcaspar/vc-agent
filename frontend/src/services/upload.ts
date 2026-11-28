import type { WorkspaceNode } from '../types';
import { clearPassword, getPassword, signalAuthRequired } from './auth';

export type ProgressHandler = (loaded: number, total: number) => void;

export interface UploadOptions {
  onProgress?: ProgressHandler;
  signal?: AbortSignal;
}

interface UploadSession<T> {
  id: string;
  offset: number;
  chunk_size: number;
  status: 'receiving' | 'processing' | 'succeeded' | 'failed';
  result: T | null;
  error: string | null;
}

interface FolderResult {
  uploaded: number;
  results: unknown[];
}

interface ZipResult extends FolderResult {
  base_path: string;
}

const DIRECT_API = import.meta.env.VITE_API_URL?.trim() ?? '';
const useDirectApi = /^https?:\/\//i.test(DIRECT_API);
const API_PREFIX = useDirectApi ? DIRECT_API.replace(/\/$/, '') : '/api';
const MULTIPART_THRESHOLD = 8 * 1024 * 1024;
const RETRYABLE_HTTP = new Set([0, 408, 429, 500, 502, 503, 504]);

function apiUrl(path: string): string {
  return API_PREFIX + path;
}

class UploadRequestError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

function uploadRequest<T>(
  method: string,
  url: string,
  body: FormData | Blob | string | null,
  { onProgress, signal }: UploadOptions,
  contentType?: string,
): Promise<T> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Upload aborted', 'AbortError'));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open(method, url);
    const password = getPassword();
    if (password) xhr.setRequestHeader('X-Access-Password', password);
    if (contentType) xhr.setRequestHeader('Content-Type', contentType);

    if (onProgress) {
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(event.loaded, event.total);
      };
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(xhr.status === 204 ? undefined as T : JSON.parse(xhr.responseText) as T);
        } catch {
          reject(new UploadRequestError(0, 'Invalid upload response'));
        }
        return;
      }
      if (xhr.status === 401) {
        clearPassword();
        signalAuthRequired();
      }
      const detail = xhr.responseText.slice(0, 300) || xhr.statusText;
      reject(new UploadRequestError(xhr.status, 'HTTP ' + xhr.status + ': ' + detail));
    };
    xhr.onerror = () => reject(new UploadRequestError(0, 'Network error'));
    xhr.onabort = () => reject(new DOMException('Upload aborted', 'AbortError'));
    const abort = () => xhr.abort();
    signal?.addEventListener('abort', abort, { once: true });
    xhr.onloadend = () => signal?.removeEventListener('abort', abort);
    xhr.send(body);
  });
}

async function retryUpload<T>(request: () => Promise<T>): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await request();
    } catch (error) {
      if (attempt === 2 || !(error instanceof UploadRequestError) || !RETRYABLE_HTTP.has(error.status)) {
        throw error;
      }
      await new Promise(resolve => setTimeout(resolve, (attempt + 1) * 650));
    }
  }
}

async function sendInChunks<T>(
  base: string, destination: string, file: File, kind: 'file' | 'zip', opts: UploadOptions,
): Promise<T> {
  const { onProgress, signal } = opts;
  const start = await uploadRequest<UploadSession<T>>('POST', base + '/uploads', JSON.stringify({
    kind, destination, size: file.size, mime_type: file.type || null,
  }), { signal }, 'application/json');
  const sessionUrl = base + '/uploads/' + encodeURIComponent(start.id);
  try {
    let offset = start.offset;
    while (offset < file.size) {
      const chunk = file.slice(offset, offset + start.chunk_size);
      const sent = await retryUpload(() => uploadRequest<UploadSession<T>>(
        'PUT', sessionUrl + '/chunks?offset=' + offset, chunk, {
          signal,
          onProgress: loaded => onProgress?.(Math.min(offset + loaded, file.size), file.size),
        }, 'application/octet-stream',
      ));
      const expectedOffset = offset + chunk.size;
      if (sent.offset !== expectedOffset) throw new Error('Unexpected workspace upload offset');
      offset = sent.offset;
      onProgress?.(offset, file.size);
    }

    let status = await retryUpload(() => uploadRequest<UploadSession<T>>(
      'POST', sessionUrl + '/complete', null, { signal },
    ));
    while (status.status === 'processing') {
      await new Promise(resolve => setTimeout(resolve, 700));
      status = await retryUpload(() => uploadRequest<UploadSession<T>>('GET', sessionUrl, null, { signal }));
    }
    if (status.status !== 'succeeded' || status.result === null) {
      throw new Error(status.error || 'Could not finalize workspace upload');
    }
    return status.result;
  } catch (error) {
    // A background save already in progress completes independently. The
    // endpoint only cancels a session that has not started publishing.
    void uploadRequest('DELETE', sessionUrl, null, {}).catch(() => undefined);
    throw error;
  }
}

export function postWorkspaceFile(
  entityId: string,
  path: string,
  file: File,
  opts: UploadOptions = {},
): Promise<WorkspaceNode> {
  const url = apiUrl('/entities/' + entityId + '/workspace');
  if (file.size >= MULTIPART_THRESHOLD) {
    return sendInChunks(url, path, file, 'file', opts);
  }
  const form = new FormData();
  form.append('file', file);
  return uploadRequest('POST', url + '/file?path=' + encodeURIComponent(path), form, opts);
}

export async function postWorkspaceFolder(
  entityId: string,
  files: File[],
  basePath = 'Inbox',
  opts: UploadOptions = {},
): Promise<FolderResult> {
  if (!files.length) return { uploaded: 0, results: [] };
  const total = files.reduce((size, file) => size + file.size, 0);
  if (total >= MULTIPART_THRESHOLD) {
    let completed = 0;
    let uploaded = 0;
    const results = [];
    for (const file of files) {
      const relative = file.webkitRelativePath || file.name;
      const path = basePath ? basePath + '/' + relative : relative;
      try {
        const node = await postWorkspaceFile(entityId, path, file, {
          signal: opts.signal,
          onProgress: loaded => opts.onProgress?.(Math.min(completed + loaded, total), total),
        });
        results.push({ id: node.id, path: node.path, size: node.size_bytes });
        uploaded++;
      } catch (error) {
        if (opts.signal?.aborted) throw error;
        results.push({ path, error: error instanceof Error ? error.message : String(error) });
      }
      completed += file.size;
      opts.onProgress?.(completed, total);
    }
    return { uploaded, results };
  }
  const form = new FormData();
  for (const file of files) {
    form.append('files', file, file.webkitRelativePath || file.name);
  }
  const url = apiUrl('/entities/' + entityId + '/workspace/upload?base_path=' + encodeURIComponent(basePath));
  return uploadRequest('POST', url, form, opts);
}

export function postWorkspaceZip(
  entityId: string,
  zipFile: File,
  opts: UploadOptions = {},
): Promise<ZipResult> {
  const url = apiUrl('/entities/' + entityId + '/workspace');
  if (zipFile.size >= MULTIPART_THRESHOLD) {
    return sendInChunks(url, zipFile.name, zipFile, 'zip', opts);
  }
  const form = new FormData();
  form.append('file', zipFile);
  return uploadRequest('POST', url + '/upload-zip', form, opts);
}

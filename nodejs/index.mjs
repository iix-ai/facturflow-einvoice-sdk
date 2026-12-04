/**
 * FacturFlow e-invoice SDK for Node.js 18+.
 *
 * Zero dependencies: uses only built-in global fetch, FormData, Blob and node:fs/promises.
 *
 *   import { FacturFlowClient } from 'facturflow-einvoice';
 *
 *   const ff = new FacturFlowClient({ apiKey: process.env.FACTURFLOW_API_KEY });
 *   const result = await ff.validateFile('invoice.xml');
 */

import { readFile } from 'node:fs/promises';
import { basename } from 'node:path';

export const DEFAULT_BASE_URL = 'https://einvoice.ii-x.com';
export const DEFAULT_RAPIDAPI_HOST = 'facturflow-zugferd-factur-x-api.p.rapidapi.com';
export const DEFAULT_TIMEOUT_MS = 60000;
export const FORMATS = Object.freeze(['pdfa3', 'cii_xml', 'ubl_xml', 'xlsx', 'datev_csv', 'csv']);
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;

/** Error thrown for non-2xx responses, network failures or invalid input. */
export class FacturFlowError extends Error {
  constructor(statusCode, detail, payload = null) {
    super(statusCode ? `HTTP ${statusCode}: ${detail}` : String(detail));
    this.name = 'FacturFlowError';
    this.statusCode = Number(statusCode) || 0;
    this.detail = typeof detail === 'string' ? detail : JSON.stringify(detail);
    this.payload = payload;
  }
}

function isXml(data) {
  const head = Buffer.from(data).subarray(0, 5).toString('utf8').trimStart().toLowerCase();
  return head.startsWith('<?xml') || head.startsWith('<rsm') || head.startsWith('<inv');
}

export class FacturFlowClient {
  /**
   * @param {object} [options]
   * @param {string} [options.apiKey] Direct API key (default env FACTURFLOW_API_KEY).
   * @param {string} [options.baseUrl] Base URL (default https://einvoice.ii-x.com).
   * @param {string} [options.rapidapiKey] RapidAPI key (default env RAPIDAPI_KEY).
   * @param {string} [options.rapidapiHost] RapidAPI host header.
   * @param {number} [options.timeout] Timeout in milliseconds.
   * @param {string} [options.fetchImpl] Custom fetch implementation.
   */
  constructor(options = {}) {
    const apiKey = options.apiKey ?? process.env.FACTURFLOW_API_KEY;
    const rapidapiKey = options.rapidapiKey ?? process.env.RAPIDAPI_KEY;
    if (apiKey && rapidapiKey) {
      throw new Error('Pass either apiKey (direct) or rapidapiKey (marketplace), not both');
    }
    this.apiKey = apiKey || null;
    this.rapidapiKey = rapidapiKey || null;
    this.rapidapiHost = options.rapidapiHost || DEFAULT_RAPIDAPI_HOST;
    this.mode = this.rapidapiKey ? 'rapidapi' : 'direct';
    const fallback = this.mode === 'rapidapi'
      ? `https://${this.rapidapiHost}`
      : (process.env.FACTURFLOW_BASE_URL || DEFAULT_BASE_URL);
    this.baseUrl = String(options.baseUrl || fallback).replace(/\/+$/, '');
    this.timeout = Number(options.timeout ?? DEFAULT_TIMEOUT_MS);
    this.fetchImpl = options.fetchImpl || globalThis.fetch;
    if (typeof this.fetchImpl !== 'function') {
      throw new Error('global fetch is unavailable: Node.js 18+ is required');
    }
  }

  _headers(extra) {
    const headers = { Accept: 'application/json', 'User-Agent': 'facturflow-node/1.0.0', ...extra };
    if (this.rapidapiKey) {
      headers['X-RapidAPI-Key'] = this.rapidapiKey;
      headers['X-RapidAPI-Host'] = this.rapidapiHost;
    } else if (this.apiKey) {
      headers['X-API-Key'] = this.apiKey;
    }
    return headers;
  }

  async _request(method, path, { body, contentType, raw = false } = {}) {
    const url = this.baseUrl + path;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeout);
    let response;
    try {
      response = await this.fetchImpl(url, {
        method,
        headers: this._headers(contentType ? { 'Content-Type': contentType } : undefined),
        body,
        signal: controller.signal,
      });
    } catch (err) {
      throw new FacturFlowError(0, `Cannot reach ${url}: ${err && err.message ? err.message : err}`);
    } finally {
      clearTimeout(timer);
    }

    if (!response.ok) {
      const text = await response.text().catch(() => '');
      let detail = text.slice(0, 400) || response.statusText;
      let parsed = null;
      try {
        parsed = JSON.parse(text);
        if (parsed && typeof parsed === 'object') {
          detail = typeof parsed.detail === 'string' ? parsed.detail : JSON.stringify(parsed.detail ?? parsed);
        }
      } catch {
        /* keep raw text */
      }
      throw new FacturFlowError(response.status, detail, parsed);
    }

    if (raw) {
      const buffer = Buffer.from(await response.arrayBuffer());
      return { status: response.status, content: buffer, headers: Object.fromEntries(response.headers) };
    }
    const text = await response.text();
    if (!text) return {};
    try {
      return JSON.parse(text);
    } catch {
      throw new FacturFlowError(response.status, 'Server returned a non-JSON body');
    }
  }

  async _sendDocument(path, data, filename) {
    const bytes = Buffer.from(data);
    if (bytes.length === 0) throw new FacturFlowError(0, 'Empty document: nothing to send');
    if (bytes.length > MAX_UPLOAD_BYTES) {
      throw new FacturFlowError(413, `Payload of ${bytes.length} bytes exceeds the 5 MB limit`);
    }
    if (isXml(bytes)) {
      return this._request('POST', path, {
        body: JSON.stringify({ xml: bytes.toString('utf8') }),
        contentType: 'application/json',
      });
    }
    const form = new FormData();
    form.append('file', new Blob([bytes], { type: 'application/octet-stream' }), basename(String(filename || 'invoice.pdf')));
    return this._request('POST', path, { body: form });
  }

  /** @returns {Promise<object>} Service status payload. */
  health() {
    return this._request('GET', '/health');
  }

  /** @param {string} [country] 'de' (ZUGFeRD) or 'fr' (Factur-X). */
  getSample(country = 'de') {
    return this._request('GET', `/api/v1/samples/${encodeURIComponent(String(country || 'de').trim().toLowerCase())}`);
  }

  validateXml(xmlStr) {
    if (typeof xmlStr !== 'string' || !xmlStr.trim()) {
      throw new FacturFlowError(0, 'xmlStr must be a non-empty string');
    }
    return this._request('POST', '/api/v1/validate', {
      body: JSON.stringify({ xml: xmlStr }),
      contentType: 'application/json',
    });
  }

  async validateFile(path) {
    return this._sendDocument('/api/v1/validate', await readFile(path), path);
  }

  /**
   * Generate an artifact from invoice JSON.
   * @returns {Promise<Buffer|{filename: string, content_type: string, data_base64: string}>}
   */
  async generate(invoiceDict, fmt = 'pdfa3', returnBase64 = false) {
    const format = String(fmt || 'pdfa3').trim().toLowerCase();
    if (!FORMATS.includes(format)) {
      throw new FacturFlowError(422, `Unsupported format "${format}"; use one of ${FORMATS.join(', ')}`);
    }
    if (!invoiceDict || typeof invoiceDict !== 'object') {
      throw new FacturFlowError(0, 'invoiceDict must be an object');
    }
    const body = JSON.stringify({ invoice: invoiceDict, format, return_base64: Boolean(returnBase64) });
    const res = await this._request('POST', '/api/v1/generate', { body, contentType: 'application/json', raw: !returnBase64 });
    return returnBase64 ? res : res.content;
  }

  extractXml(xmlStr) {
    if (typeof xmlStr !== 'string' || !xmlStr.trim()) {
      throw new FacturFlowError(0, 'xmlStr must be a non-empty string');
    }
    return this._request('POST', '/api/v1/extract', {
      body: JSON.stringify({ xml: xmlStr }),
      contentType: 'application/json',
    });
  }

  async extractFile(path) {
    return this._sendDocument('/api/v1/extract', await readFile(path), path);
  }
}

export default FacturFlowClient;

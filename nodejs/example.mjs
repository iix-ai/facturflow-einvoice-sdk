/**
 * Runnable FacturFlow Node.js example (Node.js 18+, ESM, zero dependencies).
 *
 *   node example.mjs
 *   FACTURFLOW_API_KEY=ff_live_... node example.mjs
 *   RAPIDAPI_KEY=... node example.mjs
 *   FACTURFLOW_BASE_URL=http://127.0.0.1:8000 node example.mjs
 */

import { mkdtemp, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { FacturFlowClient, FacturFlowError } from './index.mjs';

async function main() {
  const client = new FacturFlowClient({
    baseUrl: process.env.FACTURFLOW_BASE_URL || undefined,
  });
  console.log(`[1/5] client mode=${client.mode} baseUrl=${client.baseUrl}`);

  const health = await client.health();
  console.log(`[2/5] health: status=${health.status} version=${health.version}`);

  const outDir = await mkdtemp(join(tmpdir(), 'facturflow-node-'));
  const sample = await client.getSample('de');
  const xml = sample.cii_xml;
  const samplePath = join(outDir, 'sample_de.xml');
  await writeFile(samplePath, xml, 'utf8');
  console.log(`      DE ZUGFeRD sample: invoice=${sample.invoice.invoice_number} (${xml.length} chars)`);

  const validation = await client.validateXml(xml);
  console.log(
    `[3/5] validate: valid=${validation.valid} rules=${validation.rules_passed}/${validation.rules_checked} ` +
      `standard=${validation.standard_detected}`,
  );
  for (const err of validation.errors || []) console.log(`      ERROR ${err.code}: ${err.message}`);

  const pdf = await client.generate(sample.invoice, 'pdfa3');
  const pdfPath = join(outDir, 'invoice.pdf');
  await writeFile(pdfPath, pdf);
  const hybrid = pdf.subarray(0, 5).toString('latin1') === '%PDF-' && pdf.includes(Buffer.from('factur-x.xml'));
  console.log(`[4/5] generate pdfa3: ${pdf.length} bytes, hybrid_xml_embedded=${hybrid}`);

  const extraction = await client.extractFile(pdfPath);
  const datev = extraction.datev_csv || '';
  const datevPath = join(outDir, 'datev_buchungsstapel.csv');
  await writeFile(datevPath, datev, 'utf8');
  const firstLine = datev.split(/\r?\n/)[0] || '';
  console.log(`[5/5] extract: standard=${extraction.standard_detected} datev_header="${firstLine.slice(0, 16)}"`);
  console.log(`      DATEV EXTF CSV -> ${datevPath}`);

  const fileCheck = await client.validateFile(samplePath);
  console.log(`      validateFile(sample_de.xml): valid=${fileCheck.valid}`);

  const summary = {
    valid: validation.valid,
    rulesPassed: validation.rules_passed,
    rulesChecked: validation.rules_checked,
    pdfBytes: pdf.length,
    datevExtf: firstLine.startsWith('EXTF;700'),
    artifacts: [samplePath, pdfPath, datevPath],
  };
  console.log(JSON.stringify(summary, null, 2));
  return summary.valid && summary.datevExtf ? 0 : 1;
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    if (err instanceof FacturFlowError) console.error(`FacturFlowError (${err.statusCode}): ${err.detail}`);
    else console.error(err);
    process.exit(2);
  });

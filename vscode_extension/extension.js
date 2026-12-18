const { spawn } = require('node:child_process');
const { constants, realpathSync } = require('node:fs');
const { access, stat } = require('node:fs/promises');
const path = require('node:path');
const vscode = require('vscode');

function translatePdf(executable, inputPath, output) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, [inputPath], {
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    for (const stream of [child.stdout, child.stderr]) {
      stream.setEncoding('utf8');
      stream.on('data', (chunk) => output.append(chunk));
    }
    child.once('error', reject);
    child.once('close', (code, signal) => {
      if (code === 0) {
        resolve();
      } else {
        reject(new Error(signal ? `シグナル ${signal}` : `終了コード ${code}`));
      }
    });
  });
}

function activate(context) {
  const repoDir = path.dirname(realpathSync(context.extensionPath));
  const executable = process.platform === 'win32'
    ? path.join(repoDir, '.venv', 'Scripts', 'translate.exe')
    : path.join(repoDir, '.venv', 'bin', 'translate');
  const output = vscode.window.createOutputChannel('Paper Translator');
  let running = false;

  const command = vscode.commands.registerCommand('paperTranslator.translatePdf', async (resource, selection) => {
    const resources = selection?.length ? selection : [resource];
    const inputPaths = new Set(resources
      .filter((uri) => uri?.scheme === 'file' && /\.pdf$/i.test(uri.fsPath))
      .map((uri) => uri.fsPath));
    if (!inputPaths.size) return;

    if (running) {
      vscode.window.showInformationMessage('Paper Translator は翻訳を実行中です。');
      return;
    }

    running = true;
    try {
      try {
        await access(executable, constants.X_OK);
      } catch {
        vscode.window.showErrorMessage(`Paper Translator の CLI が見つかりません。${repoDir} で仮想環境を作成し、pip install -e . を実行してください。`);
        return;
      }

      let completed = 0;
      let failed = 0;
      let processed = 0;
      await vscode.window.withProgress({
        location: vscode.ProgressLocation.Notification,
        title: 'PDF を日本語に翻訳中',
      }, async (progress) => {
        for (const inputPath of inputPaths) {
          processed++;
          progress.report({ message: `${processed}/${inputPaths.size} ${path.basename(inputPath)}` });
          try {
            if (!(await stat(inputPath)).isFile()) continue;
            output.appendLine(`\n${inputPath}`);
            await translatePdf(executable, inputPath, output);
            completed++;
          } catch (error) {
            failed++;
            output.appendLine(`${inputPath}: ${error.message}`);
          }
        }
      });

      if (failed) {
        vscode.window.showErrorMessage(
          `PDF 翻訳結果（完了 ${completed} 件、失敗 ${failed} 件）`, 'ログを表示',
        ).then((action) => {
          if (action) output.show();
        });
      } else if (completed) {
        vscode.window.showInformationMessage(`PDF ${completed} 件の翻訳が完了しました。元の PDF と同じフォルダに _ja.pdf を保存しました。`);
      }
    } finally {
      running = false;
    }
  });

  context.subscriptions.push(output, command);
}

module.exports = { activate };

// 目录列表只维护任务路径；移除条目不会操作磁盘中的文件或文件夹。
class FolderListEditor extends EditableListEditor {
  constructor(root, options = {}) {
    super(root, {
      normalize: FolderListEditor.normalize, noun: "路径", pasteSeparator: "\n", buttonLabel: "添加路径",
      inputHint: "输入路径后回车添加；可粘贴多行，Shift+Enter 换行，最多 50 项。",
      emptyHint: "尚未添加路径，请在下方输入或浏览添加。",
      ...options,
    });
    this.blocked = false;
    // 正在编辑的路径与输入草稿；重新渲染（例如自动保存回包）时保留未提交的修改。
    this._editingPath = null;
    this._editingDraft = null;
    this.toggleAllButton = document.createElement("button");
    this.toggleAllButton.type = "button";
    this.toggleAllButton.className = "text-button folder-path-toggle-all";
    this.toggleAllButton.hidden = true;
    this.toggleAllButton.addEventListener("click", () => this.toggleAll());
    this.count.before(this.toggleAllButton);
  }

  toggleAll() {
    if (!this.loaded || this.blocked || !this._values.length) return;
    const enableAll = this.activeValues.length < this._values.length;
    this._disabledKeys = enableAll ? new Set() : new Set(this._values.map(FolderListEditor.key));
    this.render();
    this.updateControls();
    this.report(enableAll ? "已全部启用列表中的目录。" : "已全部关闭列表中的目录，任务将跳过它们。", "success");
    this.notifyChange();
  }

  setValues(value, disabledPaths) {
    const disabled = disabledPaths === undefined ? this.disabledValues : this.normalize(disabledPaths);
    const previous = JSON.stringify(this.disabledValues);
    this._disabledKeys = new Set(disabled.map(FolderListEditor.key));
    super.setValues(value);
    this._disabledKeys = new Set(this.disabledValues.map(FolderListEditor.key));
    if (previous !== JSON.stringify(this.disabledValues)) this.render();
    this.updateControls();
    if (!this.input.value) this.report(this.root.dataset.folderNote
      || "目录与开关自动记住，关闭的路径及其子目录会从扫描中排除。");
    // 外部更新把正在编辑的路径删掉时，结束编辑，避免留下无处保存的输入框。
    if (this._editingPath && !this._values.includes(this._editingPath)) {
      this._editingPath = null;
      this._editingDraft = null;
      this.render();
    }
  }

  get disabledValues() {
    return this._values.filter((path) => this._disabledKeys?.has(FolderListEditor.key(path)));
  }

  static contains(parent, path) {
    const boundary = FolderListEditor.key(parent);
    const candidate = FolderListEditor.key(path);
    return candidate === boundary || candidate.startsWith(boundary.endsWith("/") ? boundary : boundary + "/");
  }

  get activeValues() {
    return this._values.filter((path) => !this.disabledValues.some((parent) => FolderListEditor.contains(parent, path)));
  }

  requireActive() {
    if (!this.activeValues.length) {
      const message = this._values.length ? "目录均已关闭，请打开至少一个目录开关；关闭的上级会同时排除子目录。" : "请先输入或浏览添加至少一个待处理文件夹。";
      this.report(message, "error");
      this.focusIssue(this.list.querySelector('input[role="switch"]') || this.input);
      throw new Error(message);
    }
  }

  focusIssue(control = this.input) {
    this.root.scrollIntoView({ block: "nearest", behavior: "auto" });
    control.focus({ preventScroll: true });
  }

  setEnabled(path, enabled) {
    if (!this.loaded || this.blocked || !this._values.includes(path)) return;
    this._disabledKeys ||= new Set();
    if (enabled) this._disabledKeys.delete(FolderListEditor.key(path));
    else this._disabledKeys.add(FolderListEditor.key(path));
    this.render();
    this.updateControls();
    this.report(enabled ? "已启用，后续任务将扫描此路径；关闭的上级目录仍优先排除。" : "已关闭，后续任务将跳过此路径及其子目录。", "success");
    this.notifyChange();
    [...this.list.querySelectorAll(".folder-path-toggle input")].find((input) => input.dataset.path === path)?.focus();
  }

  importFrom(editor) {
    const existing = new Set(this.values.map(FolderListEditor.key));
    const disabled = [...this.disabledValues, ...editor.disabledValues.filter((path) => !existing.has(FolderListEditor.key(path)))];
    return this.addPaths(editor.values, disabled);
  }

  static key(path) {
    // 只对明确的 Windows 路径忽略大小写；Linux 路径保留大小写语义。
    const windows = /^[a-z]:[\\/]/i.test(path) || /^(?:\\\\|\/\/)/.test(path);
    const key = windows ? path.replace(/\\/g, "/").toLowerCase() : path;
    // 盘符根目录与盘符当前目录含义不同，不能把 C:\ 与 C: 合并。
    if (windows && /^[a-z]:\/$/.test(key)) return key;
    return key.replace(/\/+$/, "") || "/";
  }

  static normalize(value) {
    const raw = Array.isArray(value) ? value : String(value || "").split(/\r\n|\r|\n/);
    const values = [];
    const seen = new Set();
    for (const entry of raw) {
      if (typeof entry !== "string") throw new Error("路径列表中的每一项必须是文本。");
      let path = entry.trim();
      if (path.startsWith('"') && path.endsWith('"')) path = path.slice(1, -1).trim();
      if (!path) continue;
      if (/[\x00-\x1f\x7f]/.test(path) || path.length > 32768) throw new Error("路径包含控制字符或长度过长，请检查后重新添加。");
      const key = FolderListEditor.key(path);
      if (seen.has(key)) continue;
      seen.add(key);
      values.push(path);
    }
    if (values.length > 50) throw new Error("每个列表最多添加 50 个路径；本次输入未部分添加，请分批处理。");
    return values;
  }

  addPaths(value, disabledPaths) {
    if (!this.loaded || this.blocked) throw new Error("路径列表尚未就绪或当前任务正在运行，请稍后再添加。");
    const incoming = this.normalize(value);
    const combined = this.normalize([...this._values, ...incoming]);
    const added = combined.length - this._values.length;
    if (added) {
      this.setValues(combined, disabledPaths);
    }
    this.report(added ? `已添加 ${added} 个路径，自动忽略重复项。` : "这些路径已在列表中，未重复添加。", added ? "success" : "neutral");
    if (added) this.notifyChange();
    return added;
  }

  commitDraft() {
    if (this._editingPath) {
      this.commitEdit();
      if (this._editingPath) throw new Error("请先修正或取消正在编辑的路径。");
    }
    if (!this.input.value.trim()) return;
    try {
      const incoming = this.normalize(this.input.value);
      this.addPaths(incoming);
      this.input.value = "";
    } catch (error) {
      this.report(error.message, "error");
      this.focusIssue();
      throw error;
    }
  }

  add() {
    if (!this.loaded || this.blocked) return;
    try {
      if (!this.input.value.trim()) this.report(this.inputHint, "error");
      else this.commitDraft();
    } catch {
      // 错误已在行内显示，输入保留供用户修改，不弹出确认窗口。
    }
    this.input.focus();
  }

  remove(path) {
    if (!this.loaded || this.blocked || !this._values.includes(path)) return;
    const index = this._values.indexOf(path);
    this.setValues(this._values.filter((value) => value !== path));
    this.report("已从任务列表移除，不会删除磁盘中的文件夹。", "success");
    this.notifyChange();
    const buttons = this.list.querySelectorAll(".extension-remove");
    (buttons[Math.min(index, buttons.length - 1)] || this.input).focus();
  }

  notifyChange() {
    try { this.onChange(); } catch (error) { this.report(error.message, "error"); }
  }

  setDisabled(blocked) {
    this.blocked = blocked;
    this.updateControls();
  }

  updateControls() {
    super.updateControls();
    const blocked = !this.loaded || this.blocked;
    for (const node of this.root.querySelectorAll("input, textarea, button")) node.disabled = node.classList.contains("folder-path-copy") ? !this.loaded : blocked;
    // 编辑过程中固定开关，避免同一行的路径与启用状态同时变化。
    for (const toggle of this.list.querySelectorAll(".folder-path-item.is-editing .folder-path-toggle input")) toggle.disabled = true;
    this.input.setAttribute("aria-disabled", String(Boolean(blocked)));
  }

  render() {
    super.render();
    this.count.textContent = `启用 ${this.activeValues.length} / ${this._values.length} · 最多 50 个`;
    if (this.toggleAllButton) {
      const showToggleAll = this._values.length >= 2;
      this.toggleAllButton.hidden = !showToggleAll;
      if (showToggleAll) {
        const allEnabled = this.activeValues.length === this._values.length;
        this.toggleAllButton.textContent = allEnabled ? "全部关闭" : "全部启用";
        this.toggleAllButton.disabled = !this.loaded || this.blocked;
      }
    }
    const editing = this._editingPath;
    for (const row of this.list.querySelectorAll(".extension-item")) {
      row.classList.add("folder-path-item");
      const name = row.querySelector("code");
      const button = row.querySelector("button");
      const path = name.textContent;
      name.title = `双击可编辑路径：${path}`;
      name.addEventListener("dblclick", () => {
        if (this.loaded && !this.blocked && !this._editingPath) this.beginEdit(path);
      });
      const enabled = !this._disabledKeys?.has(FolderListEditor.key(path));
      const inherited = enabled && this.disabledValues.some((parent) => FolderListEditor.contains(parent, path));
      row.classList.toggle("is-disabled", !enabled || inherited);
      const label = document.createElement("label");
      label.className = "folder-path-toggle";
      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.setAttribute("role", "switch");
      toggle.setAttribute("aria-label", `启用路径 ${path}`);
      toggle.dataset.path = path;
      toggle.checked = enabled;
      toggle.disabled = !this.loaded || this.blocked || path === editing;
      toggle.addEventListener("change", () => this.setEnabled(path, toggle.checked));
      const status = document.createElement("span");
      status.textContent = inherited ? "上级已关闭" : enabled ? "启用" : "关闭";
      label.title = inherited ? "此路径自身已启用，但不会扫描关闭的上级目录及其子目录" : "关闭后保留路径，不参与后续扫描或处理";
      label.append(toggle, status);
      row.insertBefore(label, name);

      if (path === editing) {
        row.classList.add("is-editing");
        const input = document.createElement("input");
        input.type = "text";
        input.className = "folder-path-input";
        input.value = this._editingDraft ?? path;
        input.maxLength = 32768;
        input.dataset.path = path;
        input.setAttribute("aria-label", `编辑路径 ${path}`);
        input.addEventListener("input", () => { this._editingDraft = input.value; });
        input.addEventListener("keydown", (event) => {
          if (event.isComposing) return;
          if (event.key === "Enter") {
            event.preventDefault();
            this.commitEdit();
          } else if (event.key === "Escape") {
            event.preventDefault();
            this.cancelEdit();
          }
        });
        name.replaceWith(input);
        button.remove();
        row.append(
          this.createPathButton("保存", "folder-path-save", "保存路径修改", () => this.commitEdit()),
          this.createPathButton("取消", "folder-path-cancel", "取消编辑，保留原路径", () => this.cancelEdit()),
        );
        requestAnimationFrame(() => {
          if (!input.isConnected) return;
          input.focus();
          input.select();
        });
        continue;
      }

      const copy = this.createPathButton("复制", "folder-path-copy", `复制路径 ${path}`, () => this.root.dispatchEvent(new CustomEvent("folder-path-copy", { bubbles: true, detail: { path } })));
      copy.title = "复制完整路径，不改变目录或开关";
      row.insertBefore(copy, button);
      const edit = this.createPathButton("编辑", "folder-path-edit", `编辑路径 ${path}`, () => this.beginEdit(path));
      edit.title = "编辑此路径，仅修改列表中的路径";
      row.insertBefore(edit, button);
      button.textContent = "移除";
      button.title = "仅从列表移除，不删除文件夹";
      button.setAttribute("aria-label", `移除路径 ${path}`);
    }
  }

  createPathButton(text, className, label, onClick) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = text;
    button.setAttribute("aria-label", label);
    button.addEventListener("click", onClick);
    return button;
  }

  rowFor(path) {
    return [...this.list.querySelectorAll(".folder-path-item")].find((row) => {
      const code = row.querySelector("code");
      return code ? code.textContent === path : row.querySelector(".folder-path-input")?.dataset.path === path;
    });
  }

  beginEdit(path) {
    if (!this.loaded || this.blocked || !this._values.includes(path)) return;
    this._editingPath = path;
    this._editingDraft = path;
    this.render();
    this.report("正在编辑路径；回车保存，Esc 取消。");
  }

  commitEdit() {
    if (!this.loaded || this.blocked) return;
    const original = this._editingPath;
    if (!original) return;
    const input = this.list.querySelector(".folder-path-input");
    if (!input) return;
    let candidate;
    try {
      const normalized = this.normalize([input.value]);
      if (!normalized.length) {
        this.report("路径不能为空；如需删除请使用“移除”。", "error");
        input.focus();
        return;
      }
      candidate = normalized[0];
    } catch (error) {
      this.report(error.message, "error");
      input.focus();
      return;
    }
    const index = this._values.indexOf(original);
    if (index < 0) {
      this.cancelEdit();
      return;
    }
    if (candidate === original) {
      this.cancelEdit(true);
      return;
    }
    const candidateKey = FolderListEditor.key(candidate);
    if (this._values.some((value, position) => position !== index && FolderListEditor.key(value) === candidateKey)) {
      this.report("该路径已在列表中，请修改后再保存。", "error");
      input.focus();
      return;
    }
    const disabled = this.disabledValues.map((value) => (value === original ? candidate : value));
    const next = [...this._values];
    next[index] = candidate;
    this._editingPath = null;
    this._editingDraft = null;
    this.setValues(next, disabled);
    this.report("路径已修改，正在自动保存。", "success");
    this.notifyChange();
    this.rowFor(candidate)?.querySelector(".folder-path-edit")?.focus();
  }

  cancelEdit(silent = false) {
    if (!this._editingPath) return;
    const path = this._editingPath;
    this._editingPath = null;
    this._editingDraft = null;
    this.render();
    if (!silent) this.report("已取消编辑，路径保持不变。");
    this.rowFor(path)?.querySelector(".folder-path-edit")?.focus();
  }
}

// 先为各个工作台挂载同一份控件，再由任务脚本绑定各自的存储和执行逻辑。
const folderListTemplate = document.getElementById("folder-list-template");
for (const root of document.querySelectorAll("[data-folder-list]")) {
  const { folderList: id, folderLabel: title } = root.dataset;
  const content = folderListTemplate.content.cloneNode(true);
  const label = content.querySelector("label");
  const list = content.querySelector(".folder-path-list");
  const input = content.querySelector(".extension-add-input");
  const state = content.querySelector(".extension-state");
  input.id = `${id}-add-input`;
  state.id = `${id}-state`;
  label.textContent = title;
  label.htmlFor = input.id;
  list.id = id;
  list.setAttribute("aria-label", `${title}列表`);
  input.setAttribute("aria-describedby", state.id);
  content.querySelector(".extension-count").id = `${id}-hint`;
  content.querySelector(".picker-button").dataset.target = id;
  root.classList.add("field", "field-wide", "folder-list-editor", "extension-editor");
  root.prepend(content);
}

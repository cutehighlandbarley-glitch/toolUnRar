// 列表共用展示、输入和删除逻辑，具体的归一化规则由各类编辑器提供。
class EditableListEditor {
  constructor(root, {
    required = false, onChange = () => {}, normalize, noun, inputHint,
    emptyHint, requiredHint = "", pasteSeparator = " ", buttonLabel = "添加",
  }) {
    this.root = root;
    this.list = root.querySelector(".extension-list");
    this.input = root.querySelector(".extension-add-input");
    this.addButton = root.querySelector(".extension-add-button");
    this.count = root.querySelector(".extension-count");
    this.state = root.querySelector(".extension-state");
    this.required = required;
    this.onChange = onChange;
    this.normalize = normalize;
    this.noun = noun;
    this.inputHint = inputHint;
    this.emptyHint = emptyHint;
    this.requiredHint = requiredHint;
    this.pasteSeparator = pasteSeparator;
    this.buttonLabel = buttonLabel;
    this._values = [];
    this.loaded = false;
    this.pending = null;
    this.addButton.addEventListener("click", () => this.add());
    this.input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      event.preventDefault();
      event.stopPropagation();
      this.add();
    });
    this.input.addEventListener("input", () => {
      if (this.state.dataset.state === "error") this.report(this.inputHint);
    });
    this.input.addEventListener("paste", (event) => {
      const text = event.clipboardData?.getData("text");
      if (!text || !/[\r\n]/.test(text)) return;
      // 单行输入框会丢弃换行；通配规则使用分号，保留名称内部的空格。
      event.preventDefault();
      const start = this.input.selectionStart ?? this.input.value.length;
      const end = this.input.selectionEnd ?? start;
      const pasted = text.replace(/[\r\n]+/g, this.pasteSeparator);
      const value = this.input.value.slice(0, start) + pasted + this.input.value.slice(end);
      if (this.input.maxLength >= 0 && value.length > this.input.maxLength) {
        this.report(`一次输入过长，请分批添加${this.noun}`, "error");
        return;
      }
      this.input.value = value;
      this.input.setSelectionRange(start + pasted.length, start + pasted.length);
      this.input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    this.input.disabled = true;
    this.addButton.disabled = true;
    this.render();
    this.report(`正在加载已保存的${this.noun}…`);
  }

  get values() {
    return [...this._values];
  }

  setValues(value) {
    const values = this.normalize(value);
    const changed = !this.loaded || JSON.stringify(values) !== JSON.stringify(this._values);
    this._values = values;
    this.loaded = true;
    if (changed) this.render();
    this.updateControls();
    // 保存响应更新列表时保留用户正在输入的下一项。
    if (!this.input.value) this.report(this.required ? "至少保留一项；添加或删除后自动保存。" : "可以删空；添加或删除后自动保存。");
  }

  updateControls() {
    const blocked = !this.loaded || Boolean(this.pending);
    this.input.disabled = blocked;
    this.addButton.disabled = blocked;
    this.addButton.textContent = this.pending ? "正在校验…" : this.buttonLabel;
    this.root.setAttribute("aria-busy", String(Boolean(this.pending)));
    for (const button of this.list.querySelectorAll("button")) {
      button.disabled = blocked || (this.required && this._values.length === 1);
    }
  }

  report(message, kind = "neutral") {
    this.state.textContent = message;
    this.state.dataset.state = kind;
    this.input.setAttribute("aria-invalid", String(kind === "error"));
  }

  add() {
    if (!this.loaded || this.pending) return;
    try {
      const candidates = this.normalize(this.input.value);
      if (!candidates.length) {
        this.report(this.inputHint, "error");
        this.input.focus();
        return;
      }
      this.commitAddition(this.normalize([...this._values, ...candidates]), candidates.length);
      this.input.focus();
    } catch (error) {
      // 无效批次不部分写入，保留输入供修改。
      this.report(error.message, "error");
      this.input.focus();
    }
  }

  commitAddition(combined, candidateCount) {
    const added = combined.length - this._values.length;
    const duplicates = candidateCount - added;
    this.input.value = "";
    if (added) {
      this._values = combined;
      this.render();
      this.onChange();
    }
    this.report(added ? `已添加 ${added} 项${duplicates ? `，忽略 ${duplicates} 项重复${this.noun}` : ""}` : `这些${this.noun}已在列表中，未重复添加`, added ? "success" : "neutral");
  }

  remove(suffix) {
    if (!this.loaded || this.pending || !this._values.includes(suffix)) return;
    if (this.required && this._values.length === 1) {
      this.report(this.requiredHint, "error");
      return;
    }
    const index = this._values.indexOf(suffix);
    this._values = this._values.filter((value) => value !== suffix);
    this.render();
    this.onChange();
    this.report(`已删除 ${suffix}，正在自动保存`, "success");
    const buttons = this.list.querySelectorAll("button");
    const next = buttons[Math.min(index, buttons.length - 1)];
    (next && !next.disabled ? next : this.input).focus();
  }

  render() {
    this.list.replaceChildren();
    this.count.textContent = `${this._values.length} 项`;
    for (const suffix of this._values) {
      const item = document.createElement("li");
      item.className = "extension-item";
      const name = document.createElement("code");
      name.textContent = suffix;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "extension-remove";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `删除 ${suffix}`);
      remove.title = this.required && this._values.length === 1 ? this.requiredHint : `删除 ${suffix}`;
      remove.disabled = !this.loaded || Boolean(this.pending) || (this.required && this._values.length === 1);
      remove.addEventListener("click", () => this.remove(suffix));
      item.append(name, remove);
      this.list.append(item);
    }
    if (!this._values.length) {
      const empty = document.createElement("li");
      empty.className = "extension-empty";
      empty.textContent = this.loaded ? this.emptyHint : `等待加载${this.noun}列表`;
      this.list.append(empty);
    }
  }
}

class ExtensionListEditor extends EditableListEditor {
  constructor(root, options = {}) {
    super(root, {
      normalize: ExtensionListEditor.normalize,
      noun: "后缀", inputHint: "请输入后缀，例如 rar 或 .tar.gz；支持一次添加多个后缀。",
      emptyHint: "暂无跳过后缀，可在下方添加", requiredHint: "需要解压的后缀至少保留一项",
      ...options,
    });
  }

  static normalize(value) {
    const raw = Array.isArray(value) ? value : String(value || "").split(/[,;，；\s]+/);
    const values = [];
    for (const item of raw) {
      let suffix = String(item).trim().toLowerCase();
      if (!suffix) continue;
      if (/[\\/*?:<>|"\s\x00-\x1f]/.test(suffix)) throw new Error(`无效后缀：${suffix}，请勿输入文件路径或通配符`);
      if (!suffix.startsWith(".")) suffix = "." + suffix;
      if (suffix === "." || suffix.endsWith(".") || suffix.includes("..")) throw new Error(`无效后缀：${suffix}`);
      if (!values.includes(suffix)) values.push(suffix);
    }
    // 与后端保持较长后缀优先，避免复合后缀被短后缀抢先匹配。
    return values.sort((left, right) => right.length - left.length || (left < right ? -1 : left > right ? 1 : 0));
  }
}

class PatternListEditor extends EditableListEditor {
  constructor(root, { validate, onChange } = {}) {
    super(root, {
      normalize: PatternListEditor.parse, noun: "规则", onChange, pasteSeparator: ";", buttonLabel: "添加规则",
      inputHint: "请输入名称或通配规则；多项用逗号、分号或粘贴多行，名称中的空格会保留。",
      emptyHint: "暂无名称规则，仍可通过垃圾样本库识别文件",
    });
    this.validate = validate;
  }

  static parse(value) {
    // 已保存的数组逐项保留；只拆分新输入，不重排、改大小写或补点号。
    const items = Array.isArray(value) ? value : String(value || "").split(/[\r\n,;，；]+/);
    return items.map((item) => String(item).trim()).filter(Boolean);
  }

  add() {
    if (!this.loaded || this.pending) return;
    const candidates = this.normalize(this.input.value);
    if (!candidates.length) {
      this.report(this.inputHint, "error");
      this.input.focus();
      return;
    }
    // 使用后端的同一套校验和 Unicode 去重，整个批次通过后才更新列表。
    const request = Promise.resolve().then(() => this.validate([...this._values, ...candidates]))
      .then((values) => this.commitAddition(values, candidates.length))
      .catch((error) => {
        this.report(error.message, "error");
        throw error;
      })
      .finally(() => {
        if (this.pending === request) this.pending = null;
        this.updateControls();
        this.input.focus();
      });
    this.pending = request;
    this.updateControls();
    this.report("正在校验规则…");
    // 按钮事件不等待返回值，单独处理拒绝；保存和扫描仍可等待并感知错误。
    request.catch(() => {});
    return request;
  }

  async waitForPending() {
    if (this.pending) await this.pending;
  }
}

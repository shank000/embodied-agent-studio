import {catalogFetch} from './model_api_data.js';

const modelsPage = '#/model-api/models';
let catalogRequest;

function readCatalog(request) {
  if (request !== catalogFetch) return request('/catalog');
  if (!catalogRequest) {
    catalogRequest = request('/catalog').finally(() => { catalogRequest = undefined; });
  }
  return catalogRequest;
}

export const catalogModelLink = (id, view = '') =>
  id ? `${modelsPage}/${encodeURIComponent(id)}${view ? '/' + view : ''}` : modelsPage;

export function managedCatalogRef(value) {
  return value?.managed === true && typeof value.model_id === 'string' ? value : null;
}

export function createCatalogModelPicker({
  mount, selected = null, onSelect, allowedProviders = null, unboundLabel = '选择模型',
  title = '模型 API 目录', request = catalogFetch, autoload = true,
}) {
  const doc = mount.ownerDocument;
  const root = doc.createElement('div');
  root.className = 'catalog-model-picker';
  const label = doc.createElement('label');
  label.className = 'lab-method-field';
  const caption = doc.createElement('span');
  caption.textContent = title;
  const select = doc.createElement('select');
  label.append(caption, select);
  const status = doc.createElement('p');
  status.className = 'config-help';
  status.setAttribute('role', 'status');
  const links = doc.createElement('div');
  links.className = 'lab-actions';
  const modelLink = doc.createElement('a');
  modelLink.textContent = '管理模型 API ↗';
  modelLink.href = modelsPage;
  const checkLink = doc.createElement('a');
  checkLink.textContent = '查看连接检查 ↗';
  for (const link of [modelLink, checkLink]) {
    link.target = '_blank';
    link.rel = 'noopener';
  }
  const refresh = doc.createElement('button');
  refresh.type = 'button';
  refresh.className = 'secondary';
  refresh.textContent = '刷新目录';
  links.append(modelLink, checkLink, refresh);
  root.append(label, status, links);
  mount.append(root);

  let entries = [];
  let reference = managedCatalogRef(selected);
  let providers = allowedProviders;
  let ticket = 0;
  let loading = false;
  let error = '';

  const permitted = entry => !providers || providers.includes(entry.provider.provider);
  const findEntry = id => entries.find(entry => entry.model.id === id);
  const textFor = entry => [
    entry.model.name, entry.model.model, entry.provider.name,
  ].filter(Boolean).join(' · ');

  function render() {
    const id = reference?.model_id || '';
    const selectedEntry = findEntry(id);
    const visible = entries.filter(permitted);
    const option = (value, text) => {
      const node = doc.createElement('option');
      node.value = value;
      node.textContent = text;
      return node;
    };
    const options = [option('', unboundLabel), ...visible.map(entry => option(entry.model.id, textFor(entry)))];
    if (id && !visible.some(entry => entry.model.id === id)) {
      const placeholder = option(id, selectedEntry ? textFor(selectedEntry) : '已绑定的目录模型');
      placeholder.disabled = true;
      options.push(placeholder);
    }
    select.replaceChildren(...options);
    select.value = id;
    select.disabled = loading || (!visible.length && !id);
    checkLink.hidden = !id;
    checkLink.href = catalogModelLink(id, 'check');
    refresh.disabled = loading;
    if (loading) status.textContent = '正在读取当前工作区的模型…';
    else if (error) status.textContent = error;
    else if (id && !selectedEntry) status.textContent = '目录中暂未找到此连接。请到模型 API 核对或改选。';
    else if (id && !permitted(selectedEntry)) status.textContent = '此连接的协议与当前执行框架不匹配。';
    else if (id) {
      const check = selectedEntry.model.check;
      status.textContent = check?.inference_verified === true ? '模型 API 已验证'
        : check?.status === 'error' ? '模型 API 检查失败，请查看原因'
        : '可在模型 API 检查连接';
    } else status.textContent = visible.length ? '' : '目录中暂无适用的模型，请先在模型 API 添加连接。';
    status.hidden = !status.textContent;
  }

  async function load() {
    const started = ++ticket;
    loading = true;
    error = '';
    render();
    try {
      const catalog = await readCatalog(request);
      if (started !== ticket) return;
      const serviceById = new Map(catalog.providers.map(provider => [provider.id, provider]));
      entries = catalog.models.flatMap(model => {
        const provider = serviceById.get(model.provider_id);
        const ref = managedCatalogRef(model.connection_ref);
        return model.enabled && provider && ref ? [{model, provider, reference: ref}] : [];
      });
    } catch (cause) {
      if (started !== ticket) return;
      error = cause?.message || '无法读取模型 API 目录。';
    } finally {
      if (started === ticket) {
        loading = false;
        render();
        if (!error) root.dispatchEvent(new doc.defaultView.Event('catalog:loaded'));
      }
    }
  }

  refresh.addEventListener('click', () => void load());
  select.addEventListener('change', () => {
    const entry = findEntry(select.value);
    if (entry && !permitted(entry)) { render(); return; }
    reference = entry?.reference ?? null;
    onSelect?.(entry ?? null);
    render();
  });
  if (autoload) void load();
  return {
    root, select, load,
    setAllowedProviders(value) {
      if (JSON.stringify(value) === JSON.stringify(providers)) return;
      providers = value;
      render();
    },
    sync(value) { reference = managedCatalogRef(value); render(); },
    current() { return findEntry(reference?.model_id) || null; },
    destroy() { ticket += 1; root.remove(); },
  };
}

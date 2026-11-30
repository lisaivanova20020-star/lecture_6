"""
БИЗНЕС-ПРИЛОЖЕНИЕ: Трекер расходов для малого бизнеса
Цель: демонстрация быстрой разработки кроссплатформенного приложения
Для студентов направления "Бизнес-информатика"

ВАЖНО: Запускайте этот скрипт как обычный файл Python
(например, python main.py).
Не запускайте его внутри Jupyter Notebook, REPL или других
интерактивных сред, так как это может вызвать ошибку
OSError: source code not available.

Установка зависимостей (для графиков и синхронизации):
    pip install kivy matplotlib kivy-garden.matplotlib
"""

import json
import os
import csv
from datetime import datetime
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from urllib.parse import quote, urlparse

from kivy.app import App
from kivy.metrics import dp
from kivy.lang import Builder
from kivy.core.window import Window
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.properties import (
    StringProperty,
    NumericProperty,
    BooleanProperty,
    ListProperty
)
from kivy.uix.recycleview import RecycleView
from kivy.uix.behaviors import FocusBehavior
from kivy.uix.recycleview.layout import LayoutSelectionBehavior
from kivy.uix.recycleview.views import RecycleDataViewBehavior
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.image import Image
from kivy.core.image import Image as CoreImage
from kivy.uix.popup import Popup
from kivy.storage.jsonstore import JsonStore
from kivy.network.urlrequest import UrlRequest

# НОВОЕ: сертификаты для HTTPS (нужны на macOS/Windows)
try:
    import certifi
except ImportError:
    certifi = None

# НОВОЕ: графики Matplotlib.
# Kivy Garden (kivy-garden.matplotlib) на новых версиях Python/matplotlib
# ломает выбор бэкенда (ошибка "No module named 'backend_kivyagg'"),
# поэтому по умолчанию он ВЫКЛЮЧЕН: графики рисуются через Agg -> PNG.
# Чтобы попробовать Garden, поставьте USE_KIVY_GARDEN = True.
USE_KIVY_GARDEN = False

try:
    import matplotlib
    matplotlib.use('Agg')  # бэкенд без окон, не зависит от Garden
    from matplotlib.figure import Figure
except Exception:
    Figure = None

FigureCanvasKivyAgg = None
if USE_KIVY_GARDEN:
    try:
        try:
            from kivy_garden.matplotlib.backend_kivyagg import (
                FigureCanvasKivyAgg
            )
        except ImportError:
            from kivy.garden.matplotlib.backend_kivyagg import (
                FigureCanvasKivyAgg
            )
    except Exception:
        FigureCanvasKivyAgg = None


# --- НОВОЕ: общие элементы оформления ---

class StyledPopup(Popup):
    """Единый стиль всех окон приложения"""


class RoundButton(Button):
    """Скруглённая плоская кнопка с настраиваемым цветом"""
    bg_color = ListProperty([0.2, 0.6, 0.2, 1])


def info_label(text, color=(1, 1, 1, 1), bold=False,
               font_size='15sp', height=None):
    """Строка текста, выровненная по левому краю"""
    lbl = Label(
        text=text,
        color=color,
        bold=bold,
        font_size=font_size,
        size_hint_y=None,
        height=height if height else dp(28),
        halign='left',
        valign='middle'
    )
    lbl.bind(
        width=lambda inst, w: setattr(inst, 'text_size', (w, inst.height))
    )
    return lbl


# --- НОВОЕ: встроенное «демо-облако» для проверки синхронизации ---
# Введите в окне синхронизации слово  test  вместо адреса Firebase:
# приложение само поднимет локальный сервер, имитирующий Firebase.
DEMO_DB_FILE = 'demo_cloud.json'
_demo_state = {'url': None, 'db': {}}


def _demo_parts(path):
    p = urlparse(path).path
    if p.endswith('.json'):
        p = p[:-5]
    return [x for x in p.split('/') if x]


class _DemoHandler(BaseHTTPRequestHandler):
    def _send(self, data):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        node = _demo_state['db']
        for p in _demo_parts(self.path):
            node = node.get(p) if isinstance(node, dict) else None
        self._send(node)

    def _write(self, merge):
        keys = _demo_parts(self.path)
        length = int(self.headers.get('Content-Length', 0))
        data = json.loads(self.rfile.read(length) or b'null')
        node = _demo_state['db']
        for p in keys[:-1]:
            node = node.setdefault(p, {})
        if merge and isinstance(data, dict):
            if not isinstance(node.get(keys[-1]), dict):
                node[keys[-1]] = {}
            node[keys[-1]].update(data)
            for k in [k for k, v in node[keys[-1]].items() if v is None]:
                del node[keys[-1]][k]
        else:
            node[keys[-1]] = data
        with open(DEMO_DB_FILE, 'w', encoding='utf-8') as f:
            json.dump(_demo_state['db'], f, ensure_ascii=False, indent=2)
        self._send(data)

    def do_PATCH(self):
        self._write(True)

    def do_PUT(self):
        self._write(False)

    def log_message(self, *args):
        pass


def start_demo_cloud():
    """Запуск демо-сервера (один раз) и возврат его адреса"""
    if _demo_state['url']:
        return _demo_state['url']
    if os.path.exists(DEMO_DB_FILE):
        try:
            with open(DEMO_DB_FILE, encoding='utf-8') as f:
                _demo_state['db'] = json.load(f)
        except (ValueError, OSError):
            _demo_state['db'] = {}
    server = HTTPServer(('127.0.0.1', 0), _DemoHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _demo_state['url'] = f"http://127.0.0.1:{server.server_port}"
    return _demo_state['url']


# --- Бизнес-логика и модели данных ---

class ExpenseRow(RecycleDataViewBehavior, BoxLayout):
    """Модель строки расхода для RecycleView"""
    category = StringProperty('')
    description = StringProperty('')
    amount = NumericProperty(0)
    date = StringProperty('')
    key = StringProperty('')  # НОВОЕ: ключ записи в хранилище
    selected = BooleanProperty(False)
    is_income = BooleanProperty(False)  # НОВОЕ: признак дохода
    index = None

    def refresh_view_attrs(self, rv, index, data):
        """Обновление вида при изменении данных"""
        self.index = index
        return super().refresh_view_attrs(rv, index, data)


class SelectableRecycleBoxLayout(
    FocusBehavior,
    LayoutSelectionBehavior,
    BoxLayout
):
    """Наследование для возможности выбора в RecycleView"""


class ExpensesRV(RecycleView):
    """Виджет для отображения списка расходов (и доходов)"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)


# --- Экран приложения ---

class MainScreen(Screen):
    """Главный экран приложения"""
    total_expenses = NumericProperty(0)
    total_income = NumericProperty(0)   # НОВОЕ
    balance = NumericProperty(0)        # НОВОЕ

    def __init__(self, **kwargs):
        self.store = JsonStore('expenses.json')
        # НОВОЕ: отдельное хранилище для доходов
        self.income_store = JsonStore('incomes.json')
        # НОВОЕ: настройки (адрес облака)
        self.settings_store = JsonStore('settings.json')
        super().__init__(**kwargs)
        self.load_expenses()

    def load_expenses(self):
        """Загрузка расходов и доходов из локального хранилища"""
        expenses = []
        total = 0

        if os.path.exists('expenses.json'):
            with open('expenses.json', 'r', encoding='utf-8') as f:
                try:
                    data = json.load(f)
                    for key, expense in data.items():
                        amount = float(expense.get('amount', 0))
                        expenses.append({
                            'category': expense.get('category', ''),
                            'description': expense.get('description', ''),
                            'amount': amount,
                            'date': expense.get('date', ''),
                            'key': key,
                            'is_income': False
                        })
                        total += amount
                except (json.JSONDecodeError, AttributeError, ValueError):
                    pass

        # НОВОЕ: доходы добавляются в тот же список
        # (в «Общий расход» они не входят)
        total_income = 0
        for key in self.income_store.keys():
            try:
                income = self.income_store.get(key)
                amount = float(income.get('amount', 0))
            except (ValueError, TypeError, AttributeError, KeyError):
                continue
            expenses.append({
                'category': income.get('category', ''),
                'description': income.get('description', ''),
                'amount': amount,
                'date': income.get('date', ''),
                'key': key,
                'is_income': True
            })
            total_income += amount

        # Сначала новые операции
        expenses.sort(key=lambda row: row.get('date', ''), reverse=True)

        self.ids.rv.data = expenses
        self.total_expenses = total
        self.total_income = total_income
        self.balance = total_income - total

    def show_add_expense_popup(self):
        """Показать попап добавления расхода"""
        popup = AddExpensePopup(main_screen=self)
        popup.open()

    def add_expense(self, category, description, amount):
        """Добавление нового расхода (бизнес-логика)"""
        try:
            amount = float(amount)

            if amount <= 0:
                self.show_error_popup(
                    "Ошибка",
                    "Сумма должна быть больше нуля"
                )
                return False

            expense = {
                'category': category,
                'description': description,
                'amount': amount,
                'date': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

            key = f"expense_{datetime.now().timestamp()}"
            self.store.put(key, **expense)
            self.load_expenses()
            return True

        except ValueError:
            self.show_error_popup(
                "Ошибка",
                "Введите корректную сумму"
            )
            return False

    # --- НОВОЕ: доходы ---

    def show_add_income_popup(self):
        """Показать отдельное окно добавления дохода"""
        popup = AddIncomePopup(main_screen=self)
        popup.open()

    def add_income(self, category, description, amount):
        """Добавление нового дохода (бизнес-логика)"""
        try:
            amount = float(amount)

            if amount <= 0:
                self.show_error_popup(
                    "Ошибка",
                    "Сумма должна быть больше нуля"
                )
                return False

            income = {
                'category': category,
                'description': description,
                'amount': amount,
                'date': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }

            key = f"income_{datetime.now().timestamp()}"
            self.income_store.put(key, **income)
            self.load_expenses()
            self.show_error_popup(
                "Успех",
                f"Доход {amount:.2f} руб. добавлен"
            )
            return True

        except ValueError:
            self.show_error_popup(
                "Ошибка",
                "Введите корректную сумму"
            )
            return False

    # --- НОВОЕ: удаление записей ---

    def _get_deleted(self):
        """Ключи удалённых записей (чтобы облако их не вернуло)"""
        if self.settings_store.exists('deleted'):
            return set(self.settings_store.get('deleted').get('keys', []))
        return set()

    def _tombstones(self):
        """Для Firebase: значение null удаляет ключ в облаке"""
        return {k: None for k in self._get_deleted()}

    def confirm_delete(self, key, is_income, description, amount):
        """Окно подтверждения удаления записи"""
        kind = 'доход' if is_income else 'расход'
        content = BoxLayout(
            orientation='vertical',
            padding=dp(16),
            spacing=dp(12)
        )
        label = Label(
            text=f"Удалить {kind}\n«{description}» на {amount} руб.?",
            halign='center',
            valign='middle'
        )
        label.bind(
            width=lambda inst, w: setattr(inst, 'text_size', (w, None))
        )
        content.add_widget(label)

        buttons = BoxLayout(
            orientation='horizontal',
            spacing=dp(10),
            size_hint_y=None,
            height=dp(48)
        )
        cancel_btn = RoundButton(
            text='Отмена',
            bg_color=(0.35, 0.35, 0.42, 1)
        )
        delete_btn = RoundButton(
            text='Удалить',
            bg_color=(0.86, 0.27, 0.27, 1)
        )
        buttons.add_widget(cancel_btn)
        buttons.add_widget(delete_btn)
        content.add_widget(buttons)

        popup = StyledPopup(
            title='Удаление записи',
            content=content,
            size_hint=(None, None),
            size=(min(dp(420), Window.width * 0.9), dp(250))
        )
        cancel_btn.bind(on_press=popup.dismiss)

        def do_delete(*args):
            popup.dismiss()
            self.delete_record(key, is_income)

        delete_btn.bind(on_press=do_delete)
        popup.open()

    def delete_record(self, key, is_income):
        """Удаление записи дохода или расхода"""
        store = self.income_store if is_income else self.store
        if store.exists(key):
            store.delete(key)
        deleted = self._get_deleted()
        deleted.add(key.replace('.', '_'))
        self.settings_store.put('deleted', keys=sorted(deleted))
        self.load_expenses()

    def _sum_by_category(self, store):
        """Суммы по категориям и общий итог для выбранного хранилища"""
        categories = {}
        total = 0
        for key in store.keys():
            item = store.get(key)
            try:
                amount = float(item.get('amount', 0))
            except (ValueError, TypeError):
                continue
            cat = item.get('category', '') or 'Без категории'
            categories[cat] = categories.get(cat, 0) + amount
            total += amount
        return categories, total

    def show_balance(self):
        """Показать баланс: доходы, расходы и разбивку по категориям"""
        income_cats, income_total = self._sum_by_category(self.income_store)
        expense_cats, expense_total = self._sum_by_category(self.store)
        balance = income_total - expense_total

        green = (0.18, 0.8, 0.44, 1)
        red = (0.91, 0.30, 0.24, 1)

        content = BoxLayout(
            orientation='vertical',
            padding=dp(14),
            spacing=dp(8)
        )

        scroll = ScrollView(do_scroll_x=False)
        grid = GridLayout(cols=1, size_hint_y=None, spacing=dp(4))
        grid.bind(minimum_height=grid.setter('height'))

        grid.add_widget(info_label(
            'Доходы по категориям:', color=green, bold=True,
            font_size='17sp', height=dp(34)
        ))
        if income_cats:
            for category, total in income_cats.items():
                grid.add_widget(info_label(
                    f"{category}: {total:.2f} руб."
                ))
        else:
            grid.add_widget(info_label('Доходов пока нет'))

        grid.add_widget(info_label(
            'Расходы по категориям:', color=red, bold=True,
            font_size='17sp', height=dp(34)
        ))
        if expense_cats:
            for category, total in expense_cats.items():
                grid.add_widget(info_label(
                    f"{category}: {total:.2f} руб."
                ))
        else:
            grid.add_widget(info_label('Расходов пока нет'))

        scroll.add_widget(grid)
        content.add_widget(scroll)

        content.add_widget(info_label(
            f"Всего доходов: {income_total:.2f} руб.",
            color=green, font_size='16sp'
        ))
        content.add_widget(info_label(
            f"Всего расходов: {expense_total:.2f} руб.",
            color=red, font_size='16sp'
        ))
        content.add_widget(info_label(
            f"БАЛАНС: {balance:.2f} руб.",
            color=green if balance >= 0 else red,
            bold=True, font_size='22sp', height=dp(40)
        ))

        close_btn = RoundButton(
            text='Закрыть',
            size_hint_y=None,
            height=dp(48),
            bg_color=(0.45, 0.35, 0.8, 1)
        )
        content.add_widget(close_btn)

        popup = StyledPopup(
            title='Баланс',
            content=content,
            size_hint=(0.9, 0.9)
        )
        close_btn.bind(on_press=popup.dismiss)
        popup.open()

    # --- НОВОЕ: графики (Kivy Garden + Matplotlib) ---

    def _build_charts_widget(self):
        """Создание виджета с графиками Matplotlib"""
        if Figure is None:
            return Label(
                text=(
                    'Для графиков установите пакет:\n'
                    'pip install matplotlib'
                ),
                halign='center'
            )

        try:
            income_cats, income_total = self._sum_by_category(
                self.income_store
            )
            expense_cats, expense_total = self._sum_by_category(self.store)

            bg = '#1c1c21'
            fig = Figure(figsize=(12, 4), facecolor=bg)
            ax1 = fig.add_subplot(1, 3, 1)
            ax2 = fig.add_subplot(1, 3, 2)
            ax3 = fig.add_subplot(1, 3, 3)

            def draw_pie(ax, data, title, empty_text, colors=None):
                """Круговая диаграмма по категориям"""
                ax.set_facecolor(bg)
                if data:
                    ax.pie(
                        list(data.values()),
                        labels=list(data.keys()),
                        autopct='%1.0f%%',
                        colors=colors,
                        textprops={'color': 'white', 'fontsize': 9}
                    )
                else:
                    ax.text(
                        0.5, 0.5, empty_text,
                        ha='center', va='center',
                        color='white', transform=ax.transAxes
                    )
                    ax.axis('off')
                ax.set_title(title, color='white')

            # 1) Круговая: расходы по категориям
            draw_pie(
                ax1, expense_cats,
                'Расходы по категориям', 'Нет расходов'
            )

            # 2) Круговая: доходы по категориям
            draw_pie(
                ax2, income_cats,
                'Доходы по категориям', 'Нет доходов'
            )

            # 3) Столбчатая: доходы / расходы / баланс
            ax3.set_facecolor(bg)
            bars = ax3.bar(
                ['Доходы', 'Расходы', 'Баланс'],
                [income_total, expense_total, income_total - expense_total],
                color=['#2ecc71', '#e74c3c', '#7e57c2']
            )
            try:
                ax3.bar_label(bars, fmt='%.0f', color='white', fontsize=9)
            except Exception:
                pass
            ax3.set_title('Доходы, расходы и баланс', color='white')
            ax3.tick_params(colors='white')
            for spine in ax3.spines.values():
                spine.set_color('#555555')

            fig.tight_layout()
            return self._figure_to_widget(fig)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Label(
                text=f'Не удалось построить график:\n{type(e).__name__}: {e}'
            )

    def _figure_to_widget(self, fig):
        """Figure -> виджет Kivy.

        Сначала пробуем Kivy Garden (FigureCanvasKivyAgg). Если бэкенд
        не работает (ошибка 'No module named backend_kivyagg'),
        рисуем график через Agg в PNG и показываем как картинку.
        """
        if FigureCanvasKivyAgg is not None:
            try:
                return FigureCanvasKivyAgg(fig)
            except Exception:
                pass

        from matplotlib.backends.backend_agg import FigureCanvasAgg
        FigureCanvasAgg(fig)
        buf = BytesIO()
        fig.savefig(
            buf,
            format='png',
            dpi=120,
            facecolor=fig.get_facecolor()
        )
        buf.seek(0)
        texture = CoreImage(buf, ext='png').texture
        try:
            return Image(texture=texture, fit_mode='contain')
        except TypeError:
            return Image(texture=texture, allow_stretch=True)

    # --- НОВОЕ: синхронизация с облаком (Firebase Realtime DB, REST) ---

    def show_cloud_popup(self):
        """Показать окно синхронизации с облаком"""
        popup = CloudSyncPopup(main_screen=self)
        popup.open()

    def get_saved_cloud_url(self):
        """Сохранённый адрес облачной базы"""
        if self.settings_store.exists('cloud'):
            return self.settings_store.get('cloud').get('url', '')
        return ''

    def _cloud_request(self, url, on_ok, method='GET', body=None):
        """Асинхронный REST-запрос к облаку"""
        kwargs = {}
        if certifi is not None:
            kwargs['ca_file'] = certifi.where()
        UrlRequest(
            url,
            on_success=lambda req, result: on_ok(result),
            on_failure=self._cloud_fail,
            on_error=self._cloud_fail,
            req_body=json.dumps(body) if body is not None else None,
            req_headers={'Content-Type': 'application/json'},
            method=method,
            timeout=15,
            **kwargs
        )

    def _cloud_fail(self, req, error):
        """Ошибка обращения к облаку"""
        status = getattr(req, 'resp_status', None)
        prefix = f"HTTP {status}\n" if status else ''
        self.show_error_popup(
            "Ошибка облака",
            f"{prefix}{str(error)[:200]}"
        )

    def _merge_remote(self, store, remote):
        """Добавление в локальное хранилище записей, которых там нет"""
        if not isinstance(remote, dict):
            return 0
        local_keys = {k.replace('.', '_') for k in store.keys()}
        deleted = self._get_deleted()
        added = 0
        for rkey, item in remote.items():
            if (rkey in local_keys or rkey in deleted
                    or not isinstance(item, dict)):
                continue
            try:
                amount = float(item.get('amount', 0))
            except (ValueError, TypeError):
                continue
            store.put(
                rkey,
                category=item.get('category', ''),
                description=item.get('description', ''),
                amount=amount,
                date=item.get('date', '')
            )
            added += 1
        return added

    def _local_payload(self, store):
        """Данные для отправки (ключи Firebase не могут содержать точку)"""
        return {k.replace('.', '_'): store.get(k) for k in store.keys()}

    def sync_with_cloud(self, base_url, auth=''):
        """Двусторонняя синхронизация: загрузить новое и отправить своё"""
        base_url = base_url.strip().rstrip('/')
        is_demo = base_url.lower() in ('test', 'тест', 'demo')
        if is_demo:
            base_url = start_demo_cloud()
        if not base_url.startswith('http'):
            self.show_error_popup(
                "Ошибка",
                "Укажите адрес базы Firebase\n(https://...firebaseio.com)"
            )
            return False

        if not is_demo:
            self.settings_store.put('cloud', url=base_url)
        auth = auth.strip()
        suffix = f"?auth={quote(auth)}" if auth else ''
        stats = {'pulled': 0, 'pushed': 0}

        def endpoint(name):
            return f"{base_url}/{name}.json{suffix}"

        def pulled_expenses(data):
            stats['pulled'] += self._merge_remote(self.store, data)
            self._cloud_request(endpoint('incomes'), pulled_incomes)

        def pulled_incomes(data):
            stats['pulled'] += self._merge_remote(self.income_store, data)
            self.load_expenses()
            payload = self._local_payload(self.store)
            stats['pushed'] += len(payload)
            payload.update(self._tombstones())
            if payload:
                self._cloud_request(
                    endpoint('expenses'), pushed_expenses, 'PATCH', payload
                )
            else:
                pushed_expenses(None)

        def pushed_expenses(_):
            payload = self._local_payload(self.income_store)
            stats['pushed'] += len(payload)
            payload.update(self._tombstones())
            if payload:
                self._cloud_request(
                    endpoint('incomes'), finished, 'PATCH', payload
                )
            else:
                finished(None)

        def finished(_):
            self.show_error_popup(
                "Успех",
                "Синхронизация завершена\n"
                f"Получено новых записей: {stats['pulled']}\n"
                f"Отправлено записей: {stats['pushed']}"
            )

        self._cloud_request(endpoint('expenses'), pulled_expenses)
        return True

    # --- конец нового блока ---

    def show_analytics(self):
        """Показать аналитику расходов по категориям (+ графики)"""
        categories = {}
        for expense in self.ids.rv.data:
            if expense.get('is_income'):
                continue
            cat = expense['category']
            categories[cat] = (
                categories.get(cat, 0) + expense['amount']
            )

        if not categories:
            self.show_error_popup(
                "Аналитика",
                "Пока нет расходов для анализа"
            )
            return

        content = BoxLayout(
            orientation='vertical',
            padding=dp(12),
            spacing=dp(8)
        )

        # НОВОЕ: графики
        content.add_widget(self._build_charts_widget())

        close_btn = RoundButton(
            text='Закрыть',
            size_hint_y=None,
            height=dp(48),
            bg_color=(0.25, 0.45, 0.9, 1)
        )
        content.add_widget(close_btn)

        popup = StyledPopup(
            title='Аналитика',
            content=content,
            size_hint=(0.95, 0.95)
        )
        close_btn.bind(on_press=popup.dismiss)
        popup.open()

    def export_data(self):
        """Экспорт данных в CSV (демонстрация бизнес-функции)"""
        try:
            with open(
                'expenses_export.csv',
                'w',
                newline='',
                encoding='utf-8'
            ) as f:
                writer = csv.writer(f)
                writer.writerow([
                    'Категория',
                    'Описание',
                    'Сумма',
                    'Дата',
                    'Тип'
                ])

                for key in self.store.keys():
                    expense = self.store.get(key)
                    writer.writerow([
                        expense['category'],
                        expense['description'],
                        expense['amount'],
                        expense.get('date', ''),
                        'Расход'
                    ])

                # НОВОЕ: доходы в тот же файл
                for key in self.income_store.keys():
                    income = self.income_store.get(key)
                    writer.writerow([
                        income['category'],
                        income['description'],
                        income['amount'],
                        income.get('date', ''),
                        'Доход'
                    ])

            self.show_error_popup(
                "Успех",
                "Данные экспортированы в expenses_export.csv"
            )
        except Exception as e:
            self.show_error_popup(
                "Ошибка",
                str(e)
            )

    def show_error_popup(self, title, message):
        """Утилита для показа ошибок и сообщений"""
        content = BoxLayout(
            orientation='vertical',
            padding=dp(16),
            spacing=dp(12)
        )
        label = Label(text=message, halign='center', valign='middle')
        label.bind(
            width=lambda inst, w: setattr(inst, 'text_size', (w, None))
        )
        btn = RoundButton(
            text='OK',
            size_hint_y=None,
            height=dp(46),
            bg_color=(0.25, 0.55, 0.95, 1)
        )
        content.add_widget(label)
        content.add_widget(btn)

        popup = StyledPopup(
            title=title,
            content=content,
            size_hint=(None, None),
            size=(min(dp(420), Window.width * 0.9), dp(270))
        )
        btn.bind(on_press=popup.dismiss)
        popup.open()


class AddExpensePopup(StyledPopup):
    """Попап для добавления расхода"""

    def __init__(self, main_screen, **kwargs):
        super().__init__(**kwargs)
        self.main_screen = main_screen

    def save_expense(self):
        """Сохранение расхода"""
        category = self.ids.category_spinner.text
        description = self.ids.description_input.text.strip()
        amount = self.ids.amount_input.text.strip()

        if category == 'Выберите категорию':
            self.main_screen.show_error_popup(
                "Ошибка",
                "Выберите категорию"
            )
            return

        if not description or not amount:
            self.main_screen.show_error_popup(
                "Ошибка",
                "Заполните все поля"
            )
            return

        if self.main_screen.add_expense(
            category,
            description,
            amount
        ):
            self.dismiss()


# НОВОЕ: попап для добавления дохода
class AddIncomePopup(StyledPopup):
    """Попап для добавления дохода"""

    def __init__(self, main_screen, **kwargs):
        super().__init__(**kwargs)
        self.main_screen = main_screen

    def save_income(self):
        """Сохранение дохода"""
        category = self.ids.income_category_spinner.text
        description = self.ids.income_description_input.text.strip()
        amount = self.ids.income_amount_input.text.strip()

        if category == 'Выберите категорию':
            self.main_screen.show_error_popup(
                "Ошибка",
                "Выберите категорию"
            )
            return

        if not description or not amount:
            self.main_screen.show_error_popup(
                "Ошибка",
                "Заполните все поля"
            )
            return

        if self.main_screen.add_income(
            category,
            description,
            amount
        ):
            self.dismiss()


# НОВОЕ: попап синхронизации с облаком
class CloudSyncPopup(StyledPopup):
    """Окно синхронизации с облаком (Firebase Realtime Database)"""

    def __init__(self, main_screen, **kwargs):
        super().__init__(**kwargs)
        self.main_screen = main_screen
        saved_url = main_screen.get_saved_cloud_url()
        if saved_url:
            self.ids.cloud_url_input.text = saved_url

    def start_sync(self):
        """Запуск синхронизации"""
        url = self.ids.cloud_url_input.text
        auth = self.ids.cloud_auth_input.text
        if self.main_screen.sync_with_cloud(url, auth):
            self.dismiss()


# --- KV язык для описания интерфейса ---

Builder.load_string('''
#:import Window kivy.core.window.Window

<StyledPopup>:
    background: ''
    background_color: 0.11, 0.11, 0.14, 1
    separator_color: 0.25, 0.55, 0.95, 1
    title_size: '18sp'
    title_color: 1, 1, 1, 1
    overlay_color: 0, 0, 0, 0.7

<RoundButton>:
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    bold: True
    font_size: '15sp'
    text_size: self.width - dp(12), None
    halign: 'center'
    canvas.before:
        Color:
            rgba: (self.bg_color[0] * 0.7, self.bg_color[1] * 0.7, self.bg_color[2] * 0.7, 1) if self.state == 'down' else self.bg_color
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]

<FieldLabel@Label>:
    size_hint_y: None
    height: dp(24)
    text_size: self.width, None
    halign: 'left'
    color: 0.72, 0.74, 0.80, 1
    font_size: '14sp'

<StyledInput@TextInput>:
    size_hint_y: None
    height: dp(48)
    multiline: False
    background_normal: ''
    background_active: ''
    background_color: 0.17, 0.17, 0.21, 1
    foreground_color: 1, 1, 1, 1
    cursor_color: 0.35, 0.65, 1, 1
    hint_text_color: 0.5, 0.5, 0.55, 1
    font_size: '16sp'
    padding: [dp(12), max(dp(8), (self.height - self.line_height) / 2)]

<StyledSpinnerOption@SpinnerOption>:
    size_hint_y: None
    height: dp(44)
    background_normal: ''
    background_down: ''
    background_color: 0.22, 0.22, 0.28, 1
    font_size: '16sp'

<StyledSpinner@Spinner>:
    size_hint_y: None
    height: dp(48)
    background_normal: ''
    background_down: ''
    background_color: 0.17, 0.17, 0.21, 1
    font_size: '16sp'
    option_cls: 'StyledSpinnerOption'

<StatLabel@Label>:
    bold: True
    font_size: '15sp'
    text_size: self.width - dp(12), None
    halign: 'center'
    canvas.before:
        Color:
            rgba: 0.14, 0.14, 0.17, 1
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(10)]

<ExpenseRow>:
    orientation: 'horizontal'
    padding: [dp(16), dp(6), dp(12), dp(6)]
    spacing: dp(8)
    height: dp(60)
    size_hint_y: None
    canvas.before:
        Color:
            rgba: (0.2, 0.2, 0.26, 1) if self.selected else (0.14, 0.14, 0.17, 1)
        RoundedRectangle:
            pos: self.x, self.y + dp(2)
            size: self.width, self.height - dp(4)
            radius: [dp(8)]
        Color:
            rgba: (0.18, 0.8, 0.44, 1) if self.is_income else (0.91, 0.30, 0.24, 1)
        RoundedRectangle:
            pos: self.x, self.y + dp(2)
            size: dp(5), self.height - dp(4)
            radius: [dp(3)]
    Label:
        text: root.date[:10]
        font_size: '12sp'
        color: 0.6, 0.6, 0.65, 1
        size_hint_x: 0.18
        text_size: self.size
        halign: 'left'
        valign: 'middle'
    Label:
        text: root.category
        size_hint_x: 0.2
        text_size: self.size
        halign: 'left'
        valign: 'middle'
        shorten: True
    Label:
        text: root.description
        size_hint_x: 0.28
        text_size: self.size
        halign: 'left'
        valign: 'middle'
        shorten: True
    Label:
        text: ('+ ' if root.is_income else '- ') + str(root.amount) + ' руб.'
        size_hint_x: 0.28
        bold: True
        text_size: self.size
        halign: 'right'
        valign: 'middle'
        color: (0.18, 0.8, 0.44, 1) if root.is_income else (0.91, 0.30, 0.24, 1)
    RoundButton:
        text: 'X'
        font_size: '16sp'
        size_hint: None, None
        size: dp(38), dp(38)
        pos_hint: {'center_y': 0.5}
        bg_color: 0.35, 0.35, 0.42, 1
        on_press: app.root.get_screen('main').confirm_delete(root.key, root.is_income, root.description, root.amount)

<ExpensesRV>:
    viewclass: 'ExpenseRow'
    bar_width: dp(6)
    scroll_type: ['bars', 'content']
    RecycleBoxLayout:
        default_size: None, dp(60)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height
        orientation: 'vertical'

<MainScreen>:
    canvas.before:
        Color:
            rgba: 0.07, 0.07, 0.09, 1
        Rectangle:
            pos: self.pos
            size: self.size
    BoxLayout:
        orientation: 'vertical'
        padding: dp(16)
        spacing: dp(12)

        Label:
            text: 'БИЗНЕС-ТРЕКЕР РАСХОДОВ'
            font_size: '24sp'
            bold: True
            color: 0.35, 0.6, 1, 1
            size_hint_y: None
            height: dp(48)

        BoxLayout:
            orientation: 'horizontal'
            size_hint_y: None
            height: dp(72)
            spacing: dp(8)

            RoundButton:
                text: 'Добавить расход'
                on_press: root.show_add_expense_popup()
                bg_color: 0.86, 0.27, 0.27, 1

            RoundButton:
                text: 'Добавить доход'
                on_press: root.show_add_income_popup()
                bg_color: 0.15, 0.68, 0.38, 1

            RoundButton:
                text: 'Аналитика'
                on_press: root.show_analytics()
                bg_color: 0.25, 0.45, 0.9, 1

            RoundButton:
                text: 'Экспорт'
                on_press: root.export_data()
                bg_color: 0.9, 0.6, 0.15, 1

            RoundButton:
                text: 'Баланс'
                on_press: root.show_balance()
                bg_color: 0.55, 0.35, 0.85, 1

        BoxLayout:
            orientation: 'horizontal'
            size_hint_y: None
            height: dp(52)
            spacing: dp(8)

            StatLabel:
                text: 'Общий доход: ' + str(round(root.total_income, 2)) + ' руб.'
                color: 0.18, 0.8, 0.44, 1

            StatLabel:
                text: 'Общий расход: ' + str(round(root.total_expenses, 2)) + ' руб.'
                color: 0.91, 0.30, 0.24, 1

            StatLabel:
                text: 'Баланс: ' + str(round(root.balance, 2)) + ' руб.'
                color: (0.18, 0.8, 0.44, 1) if root.balance >= 0 else (0.91, 0.30, 0.24, 1)

        ExpensesRV:
            id: rv

        RoundButton:
            text: 'Синхронизация с облаком'
            on_press: root.show_cloud_popup()
            size_hint_y: None
            height: dp(46)
            font_size: '14sp'
            bg_color: 0.25, 0.3, 0.42, 1

<AddExpensePopup>:
    size_hint: None, None
    size: min(dp(520), Window.width * 0.92), min(dp(480), Window.height * 0.95)
    title: 'Добавить новый расход'

    BoxLayout:
        orientation: 'vertical'
        padding: dp(20)
        spacing: dp(10)

        FieldLabel:
            text: 'Категория:'

        StyledSpinner:
            id: category_spinner
            text: 'Выберите категорию'
            values: ['Офис', 'Зарплаты', 'Маркетинг', 'Логистика', 'Налоги', 'Прочее']

        FieldLabel:
            text: 'Описание:'

        StyledInput:
            id: description_input

        FieldLabel:
            text: 'Сумма (руб.):'

        StyledInput:
            id: amount_input
            input_filter: 'float'

        Widget:

        BoxLayout:
            orientation: 'horizontal'
            spacing: dp(10)
            size_hint_y: None
            height: dp(52)

            RoundButton:
                text: 'Отмена'
                on_press: root.dismiss()
                bg_color: 0.35, 0.35, 0.42, 1

            RoundButton:
                text: 'Сохранить'
                on_press: root.save_expense()
                bg_color: 0.86, 0.27, 0.27, 1

<AddIncomePopup>:
    size_hint: None, None
    size: min(dp(520), Window.width * 0.92), min(dp(480), Window.height * 0.95)
    title: 'Добавить новый доход'

    BoxLayout:
        orientation: 'vertical'
        padding: dp(20)
        spacing: dp(10)

        FieldLabel:
            text: 'Категория:'

        StyledSpinner:
            id: income_category_spinner
            text: 'Выберите категорию'
            values: ['Продажи', 'Услуги', 'Инвестиции', 'Аренда', 'Возврат', 'Прочее']

        FieldLabel:
            text: 'Описание:'

        StyledInput:
            id: income_description_input

        FieldLabel:
            text: 'Сумма (руб.):'

        StyledInput:
            id: income_amount_input
            input_filter: 'float'

        Widget:

        BoxLayout:
            orientation: 'horizontal'
            spacing: dp(10)
            size_hint_y: None
            height: dp(52)

            RoundButton:
                text: 'Отмена'
                on_press: root.dismiss()
                bg_color: 0.35, 0.35, 0.42, 1

            RoundButton:
                text: 'Сохранить'
                on_press: root.save_income()
                bg_color: 0.15, 0.68, 0.38, 1

<CloudSyncPopup>:
    size_hint: None, None
    size: min(dp(560), Window.width * 0.94), min(dp(500), Window.height * 0.95)
    title: 'Синхронизация с облаком'

    BoxLayout:
        orientation: 'vertical'
        padding: dp(20)
        spacing: dp(10)

        FieldLabel:
            text: 'Адрес Firebase Realtime Database:'

        StyledInput:
            id: cloud_url_input
            hint_text: 'https://проект-default-rtdb.firebaseio.com'

        FieldLabel:
            text: 'Токен доступа (необязательно):'

        StyledInput:
            id: cloud_auth_input
            password: True

        Label:
            text: 'Расходы и доходы объединяются с облаком. Для проверки без Firebase введите в поле адреса слово: test'
            font_size: '13sp'
            color: 0.6, 0.62, 0.68, 1
            text_size: self.width, None
            halign: 'left'
            valign: 'top'

        BoxLayout:
            orientation: 'horizontal'
            spacing: dp(10)
            size_hint_y: None
            height: dp(52)

            RoundButton:
                text: 'Отмена'
                on_press: root.dismiss()
                bg_color: 0.35, 0.35, 0.42, 1

            RoundButton:
                text: 'Синхронизировать'
                on_press: root.start_sync()
                bg_color: 0.25, 0.45, 0.9, 1
''')


# --- Основное приложение ---

class ExpenseTrackerApp(App):
    """Основной класс приложения"""

    def build(self):
        """Сборка интерфейса приложения"""
        self.title = "Business Expense Tracker"
        self.icon = 'icon.png'

        sm = ScreenManager()
        sm.add_widget(MainScreen(name='main'))
        return sm

    def on_pause(self):
        """Обработка паузы на мобильных устройствах"""
        return True

    def on_resume(self):
        """Обработка возобновления работы"""
        pass


# --- Точка входа ---
if __name__ == '__main__':
    ExpenseTrackerApp().run()
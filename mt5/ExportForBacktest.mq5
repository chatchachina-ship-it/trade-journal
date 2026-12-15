//+------------------------------------------------------------------+
//| ExportForBacktest.mq5                                            |
//| Выгружает свечи символа с графика и его торговые условия         |
//| для бэктеста (папка backtest/ в репозитории).                    |
//|                                                                  |
//| ТОЛЬКО ЧТЕНИЕ. Скрипт не торгует и ничего не отправляет в сеть:  |
//| он пишет два файла в папку данных терминала MQL5\Files.          |
//|                                                                  |
//| Как запустить: открыть график BTCUSD (любой таймфрейм), в        |
//| Навигаторе → Скрипты перетащить ExportForBacktest на график.     |
//| Файлы: Файл → Открыть каталог данных → MQL5 → Files.             |
//+------------------------------------------------------------------+
#property copyright   "Дневник сделок"
#property version     "1.00"
#property description "Свечи (со спредом) и условия символа в CSV для бэктеста. Только чтение."
#property script_show_inputs

input ENUM_TIMEFRAMES InpTf   = PERIOD_M5;              // Таймфрейм свечей
input datetime        InpFrom = D'2024.01.01 00:00';    // С какой даты (время сервера)
input int             InpDealsDays = 365;               // За сколько дней искать свои сделки (для комиссии)

string SwapModeName(long m)
  {
   switch((int)m)
     {
      case SYMBOL_SWAP_MODE_DISABLED:         return "disabled";
      case SYMBOL_SWAP_MODE_POINTS:           return "points";
      case SYMBOL_SWAP_MODE_CURRENCY_SYMBOL:  return "currency_symbol";
      case SYMBOL_SWAP_MODE_CURRENCY_MARGIN:  return "currency_margin";
      case SYMBOL_SWAP_MODE_CURRENCY_DEPOSIT: return "currency_deposit";
      case SYMBOL_SWAP_MODE_INTEREST_CURRENT: return "interest_current";
      case SYMBOL_SWAP_MODE_INTEREST_OPEN:    return "interest_open";
      case SYMBOL_SWAP_MODE_REOPEN_CURRENT:   return "reopen_current";
      case SYMBOL_SWAP_MODE_REOPEN_BID:       return "reopen_bid";
     }
   return "unknown";
  }

void OnStart()
  {
   string sym = _Symbol;
   MqlRates r[];
   ArraySetAsSeries(r, false);
   // Терминал докачивает историю с сервера по запросу: пробуем несколько раз.
   int n = -1;
   for(int k = 0; k < 10 && !IsStopped(); k++)
     {
      n = CopyRates(sym, InpTf, InpFrom, TimeCurrent(), r);
      if(n > 0 && r[0].time <= InpFrom + 7 * 86400) break;
      Sleep(1500);
     }
   if(n <= 0) { Print("Нет свечей: ", GetLastError()); return; }

   string tf = StringSubstr(EnumToString(InpTf), 7);
   string bars_name = "backtest_" + sym + "_" + tf + ".csv";
   int f = FileOpen(bars_name, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(f == INVALID_HANDLE) { Print("Не открыть файл: ", GetLastError()); return; }
   FileWrite(f, "time_server", "open", "high", "low", "close", "tick_volume", "spread_points");
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   for(int i = 0; i < n; i++)
      FileWrite(f, (long)r[i].time, DoubleToString(r[i].open, dg), DoubleToString(r[i].high, dg),
                DoubleToString(r[i].low, dg), DoubleToString(r[i].close, dg), r[i].tick_volume, r[i].spread);
   FileClose(f);

   // Комиссия: по своим сделкам на этом символе за InpDealsDays дней (в валюте счёта на 1 лот, за круг).
   double comm = 0, lots = 0;
   int deals = 0;
   if(HistorySelect(TimeCurrent() - (datetime)InpDealsDays * 86400, TimeCurrent()))
      for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
        {
         ulong t = HistoryDealGetTicket(i);
         if(HistoryDealGetString(t, DEAL_SYMBOL) != sym) continue;
         long e = HistoryDealGetInteger(t, DEAL_ENTRY);
         if(e != DEAL_ENTRY_IN && e != DEAL_ENTRY_OUT) continue;
         comm += HistoryDealGetDouble(t, DEAL_COMMISSION) + HistoryDealGetDouble(t, DEAL_FEE);
         if(e == DEAL_ENTRY_IN) { lots += HistoryDealGetDouble(t, DEAL_VOLUME); deals++; }
        }

   string spec_name = "backtest_" + sym + "_spec.txt";
   int s = FileOpen(spec_name, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(s == INVALID_HANDLE) { Print("Не открыть файл: ", GetLastError()); return; }
   FileWrite(s, "symbol=" + sym);
   FileWrite(s, "server=" + AccountInfoString(ACCOUNT_SERVER));
   FileWrite(s, "company=" + AccountInfoString(ACCOUNT_COMPANY));
   FileWrite(s, "account_currency=" + AccountInfoString(ACCOUNT_CURRENCY));
   FileWrite(s, "digits=" + IntegerToString(dg));
   FileWrite(s, "point=" + DoubleToString(SymbolInfoDouble(sym, SYMBOL_POINT), dg));
   FileWrite(s, "contract_size=" + DoubleToString(SymbolInfoDouble(sym, SYMBOL_TRADE_CONTRACT_SIZE), 4));
   FileWrite(s, "volume_min=" + DoubleToString(SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN), 4));
   FileWrite(s, "volume_step=" + DoubleToString(SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP), 4));
   FileWrite(s, "spread_now_points=" + IntegerToString(SymbolInfoInteger(sym, SYMBOL_SPREAD)));
   FileWrite(s, "spread_floating=" + (SymbolInfoInteger(sym, SYMBOL_SPREAD_FLOAT) ? "true" : "false"));
   FileWrite(s, "stops_level_points=" + IntegerToString(SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL)));
   FileWrite(s, "swap_mode=" + SwapModeName(SymbolInfoInteger(sym, SYMBOL_SWAP_MODE)));
   FileWrite(s, "swap_long=" + DoubleToString(SymbolInfoDouble(sym, SYMBOL_SWAP_LONG), 4));
   FileWrite(s, "swap_short=" + DoubleToString(SymbolInfoDouble(sym, SYMBOL_SWAP_SHORT), 4));
   FileWrite(s, "swap_3days=" + IntegerToString(SymbolInfoInteger(sym, SYMBOL_SWAP_ROLLOVER3DAYS)));
   FileWrite(s, "server_minus_gmt_hours_now=" + DoubleToString((double)(TimeTradeServer() - TimeGMT()) / 3600.0, 2));
   FileWrite(s, "my_deals=" + IntegerToString(deals));
   FileWrite(s, "my_lots=" + DoubleToString(lots, 2));
   FileWrite(s, "my_commission_total=" + DoubleToString(comm, 2));
   FileWrite(s, "bars=" + IntegerToString(n));
   FileWrite(s, "first_bar_server=" + TimeToString(r[0].time));
   FileWrite(s, "last_bar_server=" + TimeToString(r[n - 1].time));
   FileClose(s);

   string where = TerminalInfoString(TERMINAL_DATA_PATH) + "\\MQL5\\Files\\";
   Print("Готово: ", n, " свечей ", TimeToString(r[0].time), " — ", TimeToString(r[n - 1].time), ". Файлы: ", where, bars_name, " и ", spec_name);
   Alert("Выгрузка для бэктеста готова: ", n, " свечей. Файлы в ", where);
  }
//+------------------------------------------------------------------+

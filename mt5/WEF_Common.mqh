//+------------------------------------------------------------------+
//| WEF_Common.mqh — shared machinery for the strategy advisors.     |
//|                                                                  |
//| Seven advisors differ only in when they decide to enter. Levels, |
//| position size, the bridge protocol and the execution report are  |
//| identical, so they live here: a fix to the stop rule should not  |
//| have to be made seven times.                                     |
//|                                                                  |
//| READ THIS BEFORE SETTING AutoTrade=true                          |
//|                                                                  |
//| None of these strategies has been validated. The platform's own  |
//| measured record is -0.93% per trade over 22 closed signals, and  |
//| five of the seven strategy labels have fewer than five closed    |
//| trades each. An advisor that trades an unvalidated rule is a     |
//| loss generator with a schedule.                                  |
//|                                                                  |
//| AutoTrade defaults to false for that reason. In that mode the    |
//| advisor still reports every entry it WOULD have taken, which is  |
//| what builds the record that decides whether it should trade.     |
//+------------------------------------------------------------------+
#property strict

input string   ServerHost     = "127.0.0.1";   // Bridge host
input int      ServerPort     = 8765;          // Bridge port
input string   BridgeToken    = "";            // Shared secret (MT5_BRIDGE_TOKEN)
input int      CheckInterval  = 300;           // Seconds between checks
input double   RiskPercent    = 1.0;           // Risk per trade, % of balance
input bool     AutoTrade      = false;         // Execute, or only report
input bool     PublishToPlatform = false;      // Store decisions on the platform
input double   StopATRMult    = 2.0;           // Stop distance, in ATR
input double   TargetATRMult  = 4.0;           // Target distance, in ATR
input int      ATRPeriod      = 14;
input int      MagicBase      = 777000;        // Magic number base
input bool     NewsFilter     = true;          // Skip entries around releases
input int      NewsBeforeMin  = 2;             // Blackout starts this long before
input int      NewsAfterMin   = 3;             // ...and ends this long after
input bool     NewsHighOnly   = true;          // Only top-importance releases

datetime g_lastCheck = 0;
int      g_atrHandle = INVALID_HANDLE;

//+------------------------------------------------------------------+
//| Publication is off in the code, not only in the input default.   |
//|                                                                  |
//| An input is read when an advisor is ATTACHED. The four already   |
//| running hold PublishToPlatform=true in the terminal's memory,    |
//| the chart profiles do not store it (expert= is empty in every    |
//| .chr while the terminal runs), and a recompile does not reset    |
//| it. Changing the default alone would leave all four writing to   |
//| the database until someone re-attached them by hand.             |
//|                                                                  |
//| The publish path reads this constant instead, so the switch is   |
//| in the compiled code rather than in a value the terminal is      |
//| holding in memory.                                               |
//|                                                                  |
//| That is NOT the same as the switch being live. An earlier note   |
//| here claimed the terminal reloads an advisor the moment its .ex5 |
//| changes, so a recompile would take effect on every chart at once |
//| with no GUI step. That is false, and the evidence is in this      |
//| installation: terminal64 has been running since 25.11 10:07, the |
//| .ex5 files were rewritten 27.11 15:43, and on 30.11 the journal  |
//| still showed `Alert:` and `"stored": true` — the 25.11 build,    |
//| three days after it was replaced on disk. A command-line compile |
//| is a separate process and does not signal the running terminal.  |
//|                                                                  |
//| So: after recompiling, the terminal must be restarted, or each   |
//| advisor re-attached, or the file recompiled from inside the      |
//| MetaEditor window that terminal owns. Until then the .ex5 on     |
//| disk and the code actually executing are different programs.     |
//|                                                                  |
//| Why it is set: strategy_backtest.py, 2026-11-26. None of S1..S6  |
//| beats its own random control on ten years of H1 across four      |
//| pairs. There is nothing worth recording until that changes.      |
//|                                                                  |
//| To publish again: set this to false and recompile.               |
//+------------------------------------------------------------------+
const bool PublishDisabledInCode = true;

bool WefPublishing()
  {
   return PublishToPlatform && !PublishDisabledInCode;
  }

//+------------------------------------------------------------------+
//| News blackout.                                                   |
//|                                                                  |
//| Reads the terminal's own Economic Calendar — the same rows the   |
//| Calendar tab shows, and the same feed the backtest downloads     |
//| over HTTP, so what was measured offline is what is enforced      |
//| here. No bridge and no network: a gate that stops working when   |
//| the platform is down would be a gate that fails at exactly the   |
//| wrong moment.                                                    |
//|                                                                  |
//| Calendar times and TimeTradeServer() are both server time, so    |
//| they are compared directly. That is an assertion about the       |
//| terminal, not arithmetic I can check from here, so WefNewsProbe  |
//| prints the next release on attach: if the journal line disagrees |
//| with the Calendar tab, this gate is misaligned and the window    |
//| is sitting on the wrong hour.                                    |
//|                                                                  |
//| WHY THE WINDOW IS MINUTES AND NOT AN HOUR                        |
//|                                                                  |
//| The obvious setting — stand aside from half an hour before a     |
//| release to an hour after — was measured on 2026-11-30 and it     |
//| LOSES money. Across 13 rules, 6 timeframes and 65777 in-window   |
//| trades, entries made inside that window were BETTER than the     |
//| rest by 0.212R, and 62 of 80 cells agreed. Matching each         |
//| in-window trade against clear trades in the same hour of the day |
//| barely moved it, so it is not a London-versus-Asia artefact. A   |
//| target set twice as far as the stop needs directional movement,  |
//| and releases are when the market supplies it.                    |
//|                                                                  |
//| What a release does cost is execution. Tick data for the last 40 |
//| EURUSD releases puts the spread at 1 point in quiet trade and 3  |
//| points in the minute around the print — three times, and back to |
//| normal immediately after. That is +0.0123R on a 2xATR stop, and  |
//| it lasts about a minute, not ninety.                             |
//|                                                                  |
//| So the window covers the print itself and nothing more. Note the |
//| demo feed is a synthetic quote generator; a real broker widens   |
//| much further, which argues for keeping this gate, not for        |
//| widening the window — the extra cost is still over in seconds.   |
//+------------------------------------------------------------------+
int      g_newsFailLogged = 0;

bool WefCurrencyPair(string &base, string &quote)
  {
   string s = _Symbol;
   if(StringLen(s) < 6)
      return false;
   base  = StringSubstr(s, 0, 3);
   quote = StringSubstr(s, 3, 3);
   StringToUpper(base);
   StringToUpper(quote);
   return true;
  }

//| Scan one currency's releases. `ok` comes back false when the
//| calendar itself could not be read, which is a different thing
//| from "no releases found" and must not be confused with it.
bool WefNewsHitFor(const string currency, const datetime now,
                   string &why, bool &ok)
  {
   MqlCalendarValue values[];
   datetime from = now - (NewsAfterMin  + 1) * 60;
   datetime to   = now + (NewsBeforeMin + 1) * 60;
   int n = CalendarValueHistory(values, from, to, NULL, currency);
   if(n < 0)
     {
      ok = false;
      return false;
     }
   ok = true;

   for(int i = 0; i < n; i++)
     {
      MqlCalendarEvent ev;
      if(!CalendarEventById(values[i].event_id, ev))
         continue;
      // An all-day entry — a bank holiday, a multi-day summit — has no clock
      // time to anchor a window of minutes to.
      if(ev.time_mode != CALENDAR_TIMEMODE_DATETIME)
         continue;
      if(NewsHighOnly && ev.importance != CALENDAR_IMPORTANCE_HIGH)
         continue;
      if(!NewsHighOnly && ev.importance < CALENDAR_IMPORTANCE_MODERATE)
         continue;

      datetime t = values[i].time;
      if(now >= t - NewsBeforeMin * 60 && now <= t + NewsAfterMin * 60)
        {
         why = StringFormat("%s %s в %s", currency, ev.name,
                            TimeToString(t, TIME_DATE | TIME_MINUTES));
         return true;
        }
     }
   return false;
  }

//| True when an entry should be skipped. `why` says which release.
bool WefNewsBlackout(string &why)
  {
   why = "";
   if(!NewsFilter)
      return false;

   string base, quote;
   if(!WefCurrencyPair(base, quote))
      return false;              // not a currency pair; no calendar applies

   datetime now = TimeTradeServer();
   bool okA = true, okB = true;
   if(WefNewsHitFor(base,  now, why, okA))
      return true;
   if(WefNewsHitFor(quote, now, why, okB))
      return true;

   if(okA && okB)
      return false;

   // The calendar could not be read. Which way to fail is a real choice.
   //
   // Live, this blocks the trade: the filter exists because trading blind
   // through a release is the thing being avoided, and "I could not check"
   // is not "there is nothing there". It prints every time, so a terminal
   // with no calendar data shows up as a journal full of refusals rather
   // than as a quiet pair.
   //
   // In the Strategy Tester it lets the trade through instead, with one
   // warning. A tester run is a measurement; silently blocking every entry
   // there would not protect anything, it would just produce an empty result
   // that looks like a strategy which never triggers.
   if(MQLInfoInteger(MQL_TESTER))
     {
      if(g_newsFailLogged == 0)
        {
         g_newsFailLogged = 1;
         Print("НОВОСТНОЙ ФИЛЬТР: календарь в тестере недоступен (ошибка ",
               GetLastError(), ") — фильтр в этом прогоне НЕ ДЕЙСТВУЕТ.");
        }
      return false;
     }
   why = StringFormat("календарь недоступен (ошибка %d)", GetLastError());
   return true;
  }

//| Print the next high-importance release, so a misaligned calendar
//| is visible immediately instead of after a month of odd results.
void WefNewsProbe()
  {
   if(!NewsFilter)
     {
      Print("Новостной фильтр ВЫКЛЮЧЕН (NewsFilter=false).");
      return;
     }
   string base, quote;
   if(!WefCurrencyPair(base, quote))
     {
      Print("Новостной фильтр: ", _Symbol, " не валютная пара — фильтр не применяется.");
      return;
     }

   datetime now = TimeTradeServer();
   string best = "";
   datetime bestT = 0;
   string curs[2];
   curs[0] = base;
   curs[1] = quote;
   for(int k = 0; k < 2; k++)
     {
      MqlCalendarValue values[];
      int n = CalendarValueHistory(values, now, now + 14 * 24 * 60 * 60, NULL, curs[k]);
      if(n < 0)
        {
         Print("Новостной фильтр: календарь недоступен для ", curs[k],
               " (ошибка ", GetLastError(), "). ",
               "Включите его: Вид > Календарь, и дайте терминалу загрузить данные.");
         return;
        }
      for(int i = 0; i < n; i++)
        {
         MqlCalendarEvent ev;
         if(!CalendarEventById(values[i].event_id, ev))
            continue;
         if(ev.time_mode != CALENDAR_TIMEMODE_DATETIME)
            continue;
         if(ev.importance != CALENDAR_IMPORTANCE_HIGH)
            continue;
         if(bestT == 0 || values[i].time < bestT)
           {
            bestT = values[i].time;
            best  = curs[k] + " " + ev.name;
           }
        }
     }

   if(bestT == 0)
     {
      Print("Новостной фильтр: на ближайшие 14 дней важных релизов по ",
            base, "/", quote, " не найдено — это подозрительно, проверьте календарь.");
      return;
     }
   Print("Новостной фильтр ВКЛЮЧЁН: -", NewsBeforeMin, "/+", NewsAfterMin,
         " мин вокруг релизов ", NewsHighOnly ? "высокой важности" : "от средней",
         " по ", base, " и ", quote, ".");
   Print("  Ближайший: ", best, " в ",
         TimeToString(bestT, TIME_DATE | TIME_MINUTES),
         " (время сервера). Сверьте с вкладкой Календарь — если расходится, ",
         "окна встанут не на те часы.");
  }

//+------------------------------------------------------------------+
//| Levels. Stop at 2xATR, target at 4xATR — the same rule the       |
//| platform applies to every other source, so an advisor's signal   |
//| is judged by the same geometry as a Telegram one.                |
//+------------------------------------------------------------------+
struct WefSetup
  {
   bool     valid;
   string   action;      // "buy" | "sell"
   double   entry;
   double   tp;
   double   sl;
   double   atr;
   string   why;
  };

double WefATR()
  {
   if(g_atrHandle == INVALID_HANDLE)
      g_atrHandle = iATR(_Symbol, _Period, ATRPeriod);
   if(g_atrHandle == INVALID_HANDLE)
      return 0.0;
   double buf[];
   if(CopyBuffer(g_atrHandle, 0, 0, 1, buf) < 1)
      return 0.0;
   return buf[0];
  }

WefSetup WefBuildSetup(const string action, const string why)
  {
   WefSetup s;
   s.valid  = false;
   s.action = action;
   s.why    = why;
   s.atr    = WefATR();
   if(s.atr <= 0.0)
     {
      s.why = why + " | ATR unavailable";
      return s;
     }

   // Entry at the side the order would actually fill on, not at the mid:
   // a buy pays the ask. Using the mid would understate every spread.
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ask <= 0.0 || bid <= 0.0)
      return s;

   if(action == "buy")
     {
      s.entry = ask;
      s.sl    = ask - StopATRMult   * s.atr;
      s.tp    = ask + TargetATRMult * s.atr;
     }
   else
     {
      s.entry = bid;
      s.sl    = bid + StopATRMult   * s.atr;
      s.tp    = bid - TargetATRMult * s.atr;
     }
   s.valid = true;
   return s;
  }

//+------------------------------------------------------------------+
//| Position size from risk, never a fixed lot. A fixed lot makes    |
//| the loss depend on the stop distance, which is backwards.        |
//+------------------------------------------------------------------+
double WefLots(const double entry, const double sl)
  {
   double dist = MathAbs(entry - sl);
   if(dist <= 0.0)
      return 0.0;

   double tickVal  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tickVal <= 0.0 || tickSize <= 0.0)
      return 0.0;

   double riskMoney = AccountInfoDouble(ACCOUNT_BALANCE) * RiskPercent / 100.0;
   double lossPerLot = dist / tickSize * tickVal;
   if(lossPerLot <= 0.0)
      return 0.0;

   double lots = riskMoney / lossPerLot;
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double minL = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxL = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(step > 0.0)
      lots = MathFloor(lots / step) * step;
   if(lots < minL)
      return 0.0;            // the risk budget does not cover one lot
   if(lots > maxL)
      lots = maxL;
   return lots;
  }

//+------------------------------------------------------------------+
//| Bridge                                                           |
//+------------------------------------------------------------------+
string WefSend(const string payload)
  {
   int sock = SocketCreate();
   if(sock == INVALID_HANDLE)
     {
      Print("WEF: SocketCreate failed — enable the host in Tools > Options > Expert Advisors");
      return "";
     }
   string answer = "";
   if(SocketConnect(sock, ServerHost, ServerPort, 5000))
     {
      // uchar, not char: SocketSend/SocketRead are declared with uchar&[] and
      // the compiler refuses the conversion. WEF_Bridge.mq5 already does it
      // this way; this header did not, so nothing that included it compiled.
      uchar req[];
      // WHOLE_ARRAY converts the whole string and returns the number of
      // elements written, terminating zero included; -1 drops that zero and
      // keeps the "\n". Sizing the buffer by a character count instead would
      // make -1 eat the newline, and the bridge reads line by line — the
      // request would simply never complete on the server side.
      int len = StringToCharArray(payload + "\n", req, 0, WHOLE_ARRAY, CP_UTF8) - 1;
      if(len > 0 && SocketSend(sock, req, len) > 0)
        {
         uchar buf[];
         uint deadline = GetTickCount() + 20000;
         while(GetTickCount() < deadline)
           {
            uint avail = SocketIsReadable(sock);
            if(avail > 0)
              {
               ArrayResize(buf, (int)avail);
               int got = SocketRead(sock, buf, avail, 2000);
               if(got > 0)
                 {
                  answer += CharArrayToString(buf, 0, got, CP_UTF8);
                  if(StringFind(answer, "\n") >= 0)
                     break;
                 }
              }
            Sleep(50);
           }
        }
     }
   else
      Print("WEF: cannot reach bridge at ", ServerHost, ":", ServerPort);
   SocketClose(sock);
   return answer;
  }

string WefJsonStr(const string key, const string val)
  {
   return "\"" + key + "\":\"" + val + "\"";
  }

string WefJsonNum(const string key, const double val, const int digits)
  {
   return "\"" + key + "\":" + DoubleToString(val, digits);
  }

//+------------------------------------------------------------------+
//| Report a decision. The platform rates it, runs the quality gate  |
//| and decides on publication — the advisor does not get a more     |
//| permissive route just because the signal is ours.                |
//+------------------------------------------------------------------+
string WefReportSignal(const WefSetup &s, const int strategyId, const string name)
  {
   if(!WefPublishing() || !s.valid)
      return "";
   int d = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   string body = "{" + WefJsonStr("cmd", "signal") + ","
                 + WefJsonStr("auth", BridgeToken) + ","
                 + WefJsonStr("ticker", _Symbol) + ","
                 + WefJsonStr("action", s.action) + ","
                 + WefJsonNum("price", s.entry, d) + ","
                 + WefJsonNum("tp", s.tp, d) + ","
                 + WefJsonNum("sl", s.sl, d) + ","
                 + WefJsonNum("atr_pct", s.atr / s.entry * 100.0, 4) + ","
                 + WefJsonStr("timeframe", EnumToString(_Period)) + ","
                 + WefJsonNum("strategy_id", strategyId, 0) + ","
                 + WefJsonStr("strategy", name) + ","
                 + WefJsonStr("reasoning", s.why) + "}";
   return WefSend(body);
  }

//+------------------------------------------------------------------+
//| Report an execution. This is the only message carrying a price   |
//| the platform did not choose — the gap between requested and      |
//| filled is the one number no competitor publishes.                |
//+------------------------------------------------------------------+
void WefReportFill(const ulong ticket, const string action,
                   const double requested, const double filled,
                   const double volume)
  {
   int d = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double spread = SymbolInfoDouble(_Symbol, SYMBOL_ASK)
                   - SymbolInfoDouble(_Symbol, SYMBOL_BID);
   string body = "{" + WefJsonStr("cmd", "fill") + ","
                 + WefJsonStr("auth", BridgeToken) + ","
                 + WefJsonStr("ticker", _Symbol) + ","
                 + WefJsonStr("action", action) + ","
                 + WefJsonNum("requested_price", requested, d) + ","
                 + WefJsonNum("fill_price", filled, d) + ","
                 + WefJsonNum("spread", spread, d) + ","
                 + WefJsonNum("volume", volume, 2) + ","
                 + "\"ticket\":" + IntegerToString((long)ticket) + "}";
   string resp = WefSend(body);
   Print("WEF fill -> ", resp);
  }

//+------------------------------------------------------------------+
//| Execute, or say what would have been executed.                   |
//+------------------------------------------------------------------+
void WefAct(const WefSetup &s, const int strategyId, const string name)
  {
   if(!s.valid)
      return;

   // Checked before anything is printed, sized or sent. A setup that forms
   // inside a release window is not a setup this project wants on its record
   // either, so the gate blocks the report as well as the order.
   string newsWhy;
   if(WefNewsBlackout(newsWhy))
     {
      Print(name, " [", strategyId, "] ", _Symbol, " ", s.action,
            " — ПРОПУСК, новостное окно: ", newsWhy);
      return;
     }

   double lots = WefLots(s.entry, s.sl);
   string head = StringFormat("%s [%d] %s %s @ %s  TP %s  SL %s  (%s lots)",
                              name, strategyId, _Symbol, s.action,
                              DoubleToString(s.entry, _Digits),
                              DoubleToString(s.tp, _Digits),
                              DoubleToString(s.sl, _Digits),
                              DoubleToString(lots, 2));
   Print(head, " | ", s.why);

   string platform = WefReportSignal(s, strategyId, name);
   if(StringLen(platform) > 0)
      Print("Платформа: ", platform);

   if(!AutoTrade)
     {
      // The record still gets built: the platform stores the decision, the
      // monitor settles it at the level it reaches, and after 30 closed trades
      // there is something to judge. Trading first would only add losses to
      // the same conclusion.
      //
      // Print, not Alert. Alert opens a modal window with a sound on every
      // call, and this is the branch that runs on almost every cycle — ten
      // decisions overnight meant ten windows stacked over whatever the user
      // was doing. It also said nothing new: `head` went to the journal one
      // line above. The alarm was on the harmless case and absent from the
      // live one, which is backwards; an advisor that is only reporting
      // should be quiet.
      Print(head, " — AutoTrade=false, сделка не выставлена");
      return;
     }
   if(lots <= 0.0)
     {
      Print("WEF: risk budget does not cover the minimum lot — skipped");
      return;
     }

   MqlTradeRequest req;
   MqlTradeResult  res;
   ZeroMemory(req);
   ZeroMemory(res);
   req.action       = TRADE_ACTION_DEAL;
   req.symbol       = _Symbol;
   req.volume       = lots;
   req.type         = (s.action == "buy") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   req.price        = s.entry;
   req.sl           = s.sl;
   req.tp           = s.tp;
   req.deviation    = 20;
   req.magic        = MagicBase + strategyId;
   req.comment      = name;
   req.type_filling = ORDER_FILLING_FOK;

   if(!OrderSend(req, res) || res.retcode != TRADE_RETCODE_DONE)
     {
      Print("WEF: order rejected, retcode=", res.retcode, " ", res.comment);
      return;
     }
   // Requested vs filled: the whole point of reporting this.
   WefReportFill(res.order, s.action, s.entry, res.price, res.volume);
  }

//+------------------------------------------------------------------+
//| Handshake with the platform, retried each cycle until it works.  |
//|                                                                  |
//| Without it the advisor's first contact with the bridge is its    |
//| first setup, which on a quiet pair is hours or days away. Until  |
//| then a wrong BridgeToken, a host missing from the allowed list   |
//| in Сервис > Настройки > Советники, and a bridge that simply is   |
//| not running all look exactly like a market with no trend: an     |
//| empty journal. Silence that could mean either is the failure     |
//| this project keeps paying for.                                   |
//|                                                                  |
//| The ping costs nothing on the server — auth is checked before    |
//| the command is dispatched, so one message proves the address,    |
//| the token and the process at once.                               |
//+------------------------------------------------------------------+
bool g_bridgeOk = false;

bool WefCheckBridge()
  {
   if(!WefPublishing())
     {
      Print("ПУБЛИКАЦИЯ ВЫКЛЮЧЕНА",
            PublishDisabledInCode
            ? " в коде (PublishDisabledInCode=true в WEF_Common.mqh) — "
              "вход советника здесь ничего не решает"
            : " входом PublishToPlatform=false",
            ". Решения печатаются в журнал и в базу не идут.");
      return true;                 // nothing to check, and no reason to repeat
     }
   string resp = WefSend("{" + WefJsonStr("cmd", "ping") + ","
                         + WefJsonStr("auth", BridgeToken) + "}");
   if(StringLen(resp) == 0)
     {
      Print("МОСТ НЕДОСТУПЕН (", ServerHost, ":", ServerPort, "). Проверьте: ",
            "адрес добавлен в Сервис > Настройки > Советники; mt5_server.py запущен.");
      return false;
     }
   if(StringFind(resp, "Unauthorized") >= 0)
     {
      Print("МОСТ ОТКАЗАЛ: неверный BridgeToken. ",
            "Значение — строка MT5_BRIDGE_TOKEN в backend/.env.");
      return false;
     }
   if(StringFind(resp, "pong") < 0)
     {
      Print("Мост ответил неожиданно: ", resp);
      return false;
     }
   Print("Мост на связи: ", resp);
   return true;
  }

bool WefDue()
  {
   if(TimeCurrent() - g_lastCheck < CheckInterval)
      return false;
   g_lastCheck = TimeCurrent();
   // Keep asking until the link answers once: a bridge started after the
   // advisor was attached should not stay invisible until the next setup.
   if(!g_bridgeOk)
      g_bridgeOk = WefCheckBridge();
   return true;
  }

bool WefHasPosition(const int strategyId)
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) == _Symbol
         && PositionGetInteger(POSITION_MAGIC) == MagicBase + strategyId)
         return true;
     }
   return false;
  }

void WefBanner(const string name, const int strategyId)
  {
   Print("=== ", name, " (Strategy ID ", strategyId, ") on ", _Symbol,
         " ", EnumToString(_Period), " ===");
   Print("AutoTrade=", AutoTrade ? "ON — живые сделки" : "OFF — только отчёт",
         ", риск ", DoubleToString(RiskPercent, 2), "%",
         ", стоп ", DoubleToString(StopATRMult, 1), "xATR",
         ", цель ", DoubleToString(TargetATRMult, 1), "xATR");
   if(AutoTrade)
      Print("ВНИМАНИЕ: стратегия не прошла проверку на данных. ",
            "Измеренный результат платформы -0.93% на сделку.");
   WefNewsProbe();
  }
//+------------------------------------------------------------------+

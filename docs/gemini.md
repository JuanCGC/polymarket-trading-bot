# GEMINI.md — El Cerebro del Bot

## 1. Visión General
Este proyecto no es un simple bot de arbitraje estadístico. Mientras que los bots tradicionales solo ven números, este sistema utiliza **Gemini 2.5 Flash** para procesar el lenguaje del mundo real (noticias, reportes macro, eventos legales) y convertirlo en decisiones de inversión en milisegundos.

La tesis central es que el mercado de **Polymarket** tiene una "latencia cognitiva": los humanos tardan minutos en leer y reaccionar a una noticia, pero Gemini lo hace en menos de un segundo.

---

## 2. El Stack de Inteligencia
El bot opera con una jerarquía de procesamiento dual para maximizar la velocidad y la profundidad:

*   **Nivel 1: Procesamiento de Alta Velocidad (Groq + Llama 3.3):** Analiza los WebSockets de Binance para detectar movimientos de precio (Gaps) en aproximadamente 200ms.
*   **Nivel 2: Razonamiento Contextual (Gemini 2.5 Flash):** Analiza el flujo de noticias y determina si un movimiento de precio está justificado por un evento fundamental en ~800ms.

---

## 3. Mapa de Correlaciones (18 Reglas Críticas)
Gemini utiliza un marco de trabajo de 18 reglas predefinidas para evaluar el impacto de cada noticia en el portafolio (BTC, ETH, SOL, XRP):

### **Impactos Macro (Globales)**
*   **Tasas de la FED:** Dovish (+12%) / Hawkish (-10%).
*   **Regulación:** Aprobación de ETF (+15%) / Demandas de la SEC (-12%).
*   **Liquidez On-chain:** Movimientos de ballenas detectados por Blockchain.info.

### **Impactos Específicos (XRP)**
Dado que el usuario es un SDET especializado en automatización, la estrategia de XRP se enfoca en eventos de alta volatilidad legal:
*   **Fallo Judicial:** Victoria de Ripple (+20%) / Pérdida (-20%).
*   **Adopción:** Nuevas instituciones financieras utilizando el Ledger de XRP (+12%).

---

## 4. Confluencia y Toma de Decisiones
Gemini actúa como un **Filtro de QA** (Quality Assurance) para el capital:

| Escenario | Acción de Gemini | Resultado |
| :--- | :--- | :--- |
| Precio sube + Gap detectado | Noticia Alcista [ALTO] | **BUY_REINFORCED** (Aumenta capital vía Kelly). |
| Precio sube + Gap detectado | Noticia Bajista [CRÍTICO] | **BLOQUEADO** (Evita trampas de mercado). |
| Gap pequeño (<6%) | Noticia [CRÍTICO] | **BUY_CRITICO** (Ignora umbral de precio por urgencia). |

---

## 5. Fuentes de Verdad (Ingesta de Datos)
El sistema alimenta a Gemini mediante 6 flujos constantes de información:
1.  **Cripto Noticias:** CoinTelegraph, CoinDesk, Decrypt via RSS.
2.  **Macroeconomía:** Finnhub (FED, DXY, S&P500).
3.  **On-Chain:** Whale Alert / Blockchain.info (Movimientos ≥10 BTC).
4.  **Mainstream:** NewsAPI para sentimiento general de mercado.

---

## 6. Operational Configuration
To maximize Gemini effectiveness, the bot operates exclusively during peak US market hours:
*   **Window:** 10:00 AM – 6:00 PM ET.
*   **Reason:** Aligns with Wall Street open and official Fed announcements.

---

## 7. Módulo de Auditoría (QA Debug)
Para garantizar la transparencia, Gemini registra cada decisión descartada en el **Signal Audit Log**. Esto permite revisar por qué un gap (como el de **XRP de 6.2%** visto el 12/05/2026) no resultó en un trade debido a filtros de volatilidad o contradicción de noticias.

---
*Documentación generada para el proyecto Polymarket Bot — Mayo 2026.*
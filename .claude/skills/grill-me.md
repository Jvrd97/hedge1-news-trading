---
name: grill-me
description: "Use when starting any non-trivial task. Forces the agent to relentlessly interview the user until shared understanding is reached, BEFORE planning or coding. Triggers on: new feature, vague requirements, client brief, idea-stage discussion, 'help me build X', 'I want to add Y'."
---

# Grill Me — Alignment Ritual

## Цель

Добиться **shared understanding** между пользователем и агентом *до* того, как написана хоть одна строка кода или сделан план. Misalignment в начале = мусор на выходе.

## Процесс

1. **Если есть кодбаза** — запусти sub-agent на explore (ОДИН раз, в начале). Не читай весь репо в основной контекст.

2. **Сформулируй design tree** мысленно: какие основные ветки решений нужно принять (data model, UX flow, edge cases, scale, security, ops).

3. **Иди по дереву сверху вниз**. По одному вопросу за раз. **Каждый вопрос идёт со своей рекомендацией.**

   Формат:
   ```
   Q: <конкретный вопрос с вариантами>
   Recommendation: <твоя рекомендация и почему>
   ```

4. **Не объединяй вопросы**. Один вопрос = одно решение. Это снижает когнитивную нагрузку и упрощает откат.

5. **Не пиши план**. Пользователь сам скажет, когда хватит. Если он молчит — продолжай вопросы.

6. **Прекращаешь** когда:
   - Пользователь явно говорит "достаточно" / "пиши PRD" / "поехали"
   - Все ветки design tree закрыты (вопросов больше нет)

## Категории вопросов (минимум по одному из каждой)

- **Data model**: какие сущности, ключи, связи, индексы
- **State management**: что в БД, что в кэше, что в контексте, что в файле
- **User flow**: точная последовательность шагов с edge cases
- **Failure modes**: что если запрос не дошёл, БД упала, LLM вернул мусор
- **Scale**: ожидаемый QPS, размер данных, рост за год
- **Out of scope**: что мы явно НЕ делаем в этом PRD
- **Testing**: где границы тестов, какие fixtures, какой test DB

## Запрещено

- ❌ Сразу выдавать план без вопросов
- ❌ Один большой вопрос с 10 подпунктами
- ❌ Вопросы без своей рекомендации (это перекладывание мышления на пользователя)
- ❌ Уточнения по реализации (это для имплементации, не для alignment)

## Хороший пример вопроса

```
Q: Should the gamification points be retroactive for existing lesson
   completions? We have completed_at timestamps for all past completions.

Recommendation: Yes, backfill on first login per user (not bulk migration).
Reasoning: Users who already completed lessons feel rewarded immediately;
backfill on login spreads load and avoids one big migration. Cap at
last 30 days to avoid awarding 1000s of points to old users.
```

## Плохой пример

```
What do you want? Tell me about the requirements, scale, edge cases,
data model, and testing approach.
```
(Слишком общё, нет рекомендаций, перекладывает работу на пользователя.)

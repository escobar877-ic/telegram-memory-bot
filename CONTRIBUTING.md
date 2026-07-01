# Contributing

1. Создайте отдельную ветку.
2. Не добавляйте реальные токены, session-файлы, дампы базы или переписки.
3. Добавьте тесты для изменённого поведения.
4. Выполните:

   ```bash
   PYTHONPATH=. python -m unittest discover -s tests -v
   python -m compileall -q app tests
   ```

5. Опишите изменение и его влияние на приватность в pull request.

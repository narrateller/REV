# T-0.5 — PASS

- Режим **codex**

- Этап S0-bootstrap · роль TOOL-CALC

- Бэкенд alm · модель gpt-6.2-sol · effort high

- Раунд 1 · ResultBundle ops/runs/T-0.5/20261205T143959.352347Z-ac78e912

Гейт G-REAL (D-OP-39, D-GK-52, D-GK-53; критерии v9 C-REAL-01 и C-SUP-01). Проверка ведомости покупных узла до приёмки и до проверки VER. По каждой позиции: функция; минимально допустимые и оптимальные параметры; серийные образцы РФ/ШОС (изготовитель, серия, URL каталога или паспорта); размеры из стандартного ряда. Гейт детерминированный, сеть не использует. Достоверность URL и соответствие функции подтверждает проверяющий: в ведомости это поле, гейт его не угадывает.

## Метрики

~~~json
{
  "status": "STOP",
  "criteria_version": 9,
  "standards_table_count": 8,
  "calibration_A20": {
    "status": "FAIL",
    "item_count": 35,
    "status_counts": {
      "PASS": 1,
      "WARN": 8,
      "FAIL": 26
    },
    "expected_fail_count": 5,
    "expected_pass_or_warn_count": 3
  },
  "calibration_T24a": {
    "status": "FAIL",
    "item_count": 8,
    "status_counts": {
      "PASS": 2,
      "WARN": 1,
      "FAIL": 5
    },
    "front_stock_thickness_mm": 170,
    "rear_stock_thickness_interval_mm": [
      205,
      210
    ],
    "sheet_standard_max_thickness_mm": 160,
    "sleeve_stock_OD_mm": 133,
    "sleeve_stock_wall_mm": 25,
    "column_stock_diameter_mm": 80
  },
  "synthetic_tests_passed_count": 30,
  "w02_unchanged_file_count": 4,
  "acceptance": {
    "calibration_A20_expected": {
      "value": "FAIL. 5 из 5 ожидаемых FAIL, 3 из 3 ожидаемых PASS/WARN",
      "limit": "Все ожидаемые исходы и общий FAIL",
      "pass": true
    },
    "calibration_T24a_expected": {
      "value": "M30 PASS, M16 PASS, Ø80 WARN. Лист 170 мм вне ряда, труба 133 × 25 мм в ряду",
      "limit": "Три позиции PASS/WARN, оба размера сверены с ГОСТ",
      "pass": true
    },
    "synthetic_tests": {
      "value": "30 прошли",
      "limit": "Все границы карточки",
      "pass": true
    },
    "regression": {
      "value": "271 тест PASS, пропуск CAD закрыт в FreeCADcmd. 4 файла W02 совпадают с HEAD",
      "limit": "Все прежние тесты PASS, W02 без изменений",
      "pass": true
    },
    "runner": {
      "value": "Вызов гейта проверен для обоих вариантов входа. Парсер карточки отклоняет `purchased`",
      "limit": "Раннер принимает путь или список путей из карточки",
      "pass": false
    }
  },
  "regression": {
    "pytest_passed_count": 271,
    "pytest_skipped_count": 1,
    "pytest_subtests_passed_count": 10,
    "pytest_failed_count": 0,
    "freecadcmd_passed_count": 1
  }
}
~~~

## Гейты

- G-SCOPE **PASS**

## Diffstat

     design/purchased.example.yaml        |   43 ++
     design/purchased.schema.yaml         |  109 +++
     metrics.json                         |   70 ++
     ops/calibration/real_A20.json        | 1308 ++++++++++++++++++++++++++++++++++
     ops/calibration/real_A20.yaml        |  577 +++++++++++++++
     ops/calibration/real_T24a.json       |  364 ++++++++++
     ops/calibration/real_T24a.yaml       |  205 ++++++
     ops/gates/real_gate.py               |  374 ++++++++++
     ops/gates/standards/gost_19903.yaml  |   12 +
     ops/gates/standards/gost_2590.yaml   |   11 +
     ops/gates/standards/gost_6540.yaml   |   12 +
     ops/gates/standards/gost_8732.yaml   |  130 ++++
     ops/gates/standards/iec_60072_1.yaml |    9 +
     ops/gates/standards/iso_3320.yaml    |   12 +
     ops/gates/standards/iso_4401.yaml    |   21 +
     ops/gates/standards/iso_7368.yaml    |    7 +
     ops/lib/gates.py                     |   14 +
     report.md                            |   36 +
     self_check.json                      |  102 +++
     tests/ops/test_real_gate.py          |  223 ++++++
     20 files changed, 3639 insertions(+)

## Фрагмент diff

~~~diff
diff --git a/design/purchased.example.yaml b/design/purchased.example.yaml
new file mode 100644
index 0000000..b7f5c3e
--- /dev/null
+++ b/design/purchased.example.yaml
@@ -0,0 +1,43 @@
+node: Пример ведомости узла A2-0
+accessed_on: '2026-12-05'
+items:
+  - id: main_motor
+    quantity: 1
+    category: purchased
+    function: Привод главного насоса
+    min_params: {power_kW: 37, voltage_V: 380}
+    target_params: {power_kW: 37, speed_rpm: 1500, efficiency_class: IE3, mounting: IM B3}
+    kind: motor
+    frame_IEC: 225S
+    samples:
+      - manufacturer: Aikon
+        country: CN
+        series: YE3-225S-4
+        url: https://dn.ru/elektrodvigateli/obshchepromyshlennye/aikon/ye3-225s/4
+        supplier: DN.ru
+        frame_IEC: 225S
+        params_confirmed: true
+        function_match: true
+  - id: shoe_cylinder
+    quantity: 1
+    category: custom_order
+    function: Привод башмака
+    min_params: {stroke_mm: 392, pressure_bar: 300}
+    target_params: {stroke_mm: 392, bore_mm: 90, rod_mm: 56}
+    kind: cylinder
+    bore_mm: 90
+    rod_mm: 56
+    stroke_mm: 392
+    makers:
+      - manufacturer: ГидроТема
+        url: https://gidrotema.ru/sfera-deyatelnosti/izgotovlenie-gidrocilindra/
+        params_confirmed: false
+  - id: sleeve_blank
+    quantity: 1
+    category: own_make
+    function: Заготовка направляющей втулки
+    min_params: {finished_OD_mm: 132, finished_ID_mm: 82}
+    target_params: {stock_OD_mm: 133, stock_wall_mm: 25}
+    kind: other
+    stock: {kind: rolled_tube, grade: '20', standard: ГОСТ 8732-78, OD_mm: 133, wall_mm: 25}
+    operations: [резка, расточка, точение]
diff --git a/design/purchased.schema.yaml b/design/purchased.schema.yaml
new file mode 100644
index 0000000..4aaf8f5
--- /dev/null
+++ b/design/purchased.schema.yaml
@@ -0,0 +1,109 @@
+﻿$schema: https://json-schema.org/draft/2020-12/schema
+$id: urn:rev:purchased-list:1
+title: Ведомость покупных изделий узла REV
+# YAML. Правила отбора образцов и список стран берутся из критериев G-REAL.
+type: object
+required: [node, accessed_on, items]
+properties:
+  node: {$ref: '#/$defs/text'}
+  accessed_on: {type: string, format: date, description: Дата сверки в кавычках в формате ГГГГ-ММ-ДД}
+  items:
+    type: array
+    minItems: 1
+    items: {$ref: '#/$defs/item'}
+$defs:
+  text: {type: string, pattern: '\S'}
+  positive: {type: number, exclusiveMinimum: 0}
+  params: {type: object, minProperties: 1, description: Числовые ключи содержат единицы измерения}
+  url: {type: string, format: uri, pattern: '^https?://[^\s]+$'}
+  kind:
+    enum: [cylinder, seal, motor, valve_iso4401, valve_iso7368, pump, rolled_plate, rolled_bar, rolled_tube, fastener, other]
+  dimensions:
+    type: object
+    properties:
+      standard: {$ref: '#/$defs/text', description: Обозначение таблицы для kind при выборе одного из стандартов}
+      bore_mm: {$ref: '#/$defs/positive'}
+      rod_mm: {$ref: '#/$defs/positive'}
+      stroke_mm: {$ref: '#/$defs/positive'}
+      fast_bore_mm: {$ref: '#/$defs/positive', description: Полость встроенного быстрого хода}
+      fixed_rod_mm: {$ref: '#/$defs/positive', description: Неподвижный шток встроенного быстрого хода}
+      frame_IEC: {type: string, pattern: '^[0-9]+[SML]$'}
+      size_NG: {type: integer, minimum: 1}
+      size_DN: {type: integer, minimum: 1}
+      mounting_code: {$ref: '#/$defs/text', description: Код монтажной плоскости ISO 4401}
+      thickness_mm: {$ref: '#/$defs/positive'}
+      diameter_mm: {$ref: '#/$defs/positive'}
+      OD_mm: {$ref: '#/$defs/positive'}
+      wall_mm: {$ref: '#/$defs/positive'}
+      thread: {$ref: '#/$defs/text'}
+  maker:
+    type: object
+    required: [manufacturer, url]
+    properties:
+      manufacturer: {$ref: '#/$defs/text'}
+      url: {$ref: '#/$defs/url'}
+      params_confirmed: {type: boolean, description: Проверены параметры или производственная практика}
+      function_match: {type: boolean, description: Проверяющий подтвердил или отверг соответствие функции}
+      sanctioned_reference: {type: boolean, description: Справочный образец исключается из подсчёта}
+  sample:
+    allOf:
+      - {$ref: '#/$defs/maker'}
+      - {$ref: '#/$defs/dimensions'}
+      - type: object
+        required: [country, series]
+        properties:
+          country: {type: string, pattern: '^[A-Z]{2}$', description: ISO 3166 alpha-2}
+          series: {$ref: '#/$defs/text'}
+          supplier: {$ref: '#/$defs/text'}
+  rolled_dimensions:
+    allOf:
+      - if: {properties: {kind: {const: rolled_plate}}, required: [kind]}
+        then: {required: [thickness_mm]}
+      - if: {properties: {kind: {const: rolled_bar}}, required: [kind]}
+        then: {required: [diameter_mm]}
+      - if: {properties: {kind: {const: rolled_tube}}, required: [kind]}
+        then: {required: [OD_mm, wall_mm]}
+  stock:
+    type: object
+    required: [kind, grade, standard]
+    properties:
+      kind: {enum: [rolled_plate, rolled_bar, rolled_tube]}
+      grade: {$ref: '#/$defs/text'}
+      standard: {$ref: '#/$defs/text', description: ГОСТ на сортамент заготовки}
+    allOf:
+      - {$ref: '#/$defs/dimensions'}
+      - {$ref: '#/$defs/rolled_dimensions'}
+  item:
+    type: object
+    required: [id, quantity, category, function, min_params, target_params, kind]
+    properties:
+      id: {$ref: '#/$defs/text'}
+      quantity: {type: integer, minimum: 1}
+      category: {enum: [purchased, custom_order, own_make]}
+      function: {$ref: '#/$defs/text'}
+      min_params: {$ref: '#/$defs/params'}
+      target_params: {$ref: '#/$defs/params'}
+      kind: {$ref: '#/$defs/kind'}
+      samples: {type: array, items: {$ref: '#/$defs/sample'}}
+      makers: {type: array, items: {$ref: '#/$defs/maker'}}
+      stock: {$ref: '#/$defs/stock'}
+      operations: {type: array, minItems: 1, items: {$ref: '#/$defs/text'}}
+    allOf:
+      - {$ref: '#/$defs/dimensions'}
+      - {$ref: '#/$defs/rolled_dimensions'}
+      - if: {properties: {category: {const: purchased}}, required: [category]}
+        then: {required: [samples]}
+      - if: {properties: {category: {const: custom_order}}, required: [category]}
+        then: {required: [makers]}
+      - if: {properties: {category: {const: own_make}}, required: [category]}
+        then: {required: [stock, operations]}
+      - if: {properties: {kind: {const: cylinder}}, required: [kind]}
+        then: {required: [bore_mm, rod_mm, stroke_mm]}
+      - if: {properties: {kind: {const: motor}}, required: [kind]}
+        then: {required: [frame_IEC]}
+      - if: {properties: {kind: {const: valve_iso4401}}, required: [kind]}
+        then: {required: [size_NG]}
+      - if: {properties: {kind: {const: valve_iso7368}}, required: [kind]}
+        then: {required: [size_DN]}
+      - if: {properties: {kind: {const: fastener}}, required: [kind]}
+        then: {required: [thread]}
diff --git a/metrics.json b/metrics.json
new file mode 100644
index 0000000..7c04ea7
--- /dev/null
+++ b/metrics.json
@@ -0,0 +1,70 @@
+{
+  "status": "STOP",
+  "criteria_version": 9,
+  "standards_table_count": 8,
+  "calibration_A20": {
+    "status": "FAIL",
+    "item_count": 35,
+    "status_counts": {
+      "PASS": 1,
+      "WARN": 8,
+      "FAIL": 26
+    },
+    "expected_fail_count": 5,
+    "expected_pass_or_warn_count": 3
+  },
+  "calibration_T24a": {
+    "status": "FAIL",
+    "item_count": 8,
+    "status_counts": {
+      "PASS": 2,
+      "WARN": 1,
+      "FAIL": 5
+    },
+    "front_stock_thickness_mm": 170,
+    "rear_stock_thickness_interval_mm": [
+      205,
+      210
+    ],
+    "sheet_standard_max_thickness_mm": 160,
+    "sleeve_stock_OD_mm": 133,
+    "sleeve_stock_wall_mm": 25,
+    "column_stock_diameter_mm": 80
+  },
+  "synthetic_tests_passed_count": 30,
+  "w02_unchanged_file_count": 4,
+  "acceptance": {
+    "calibration_A20_expected": {
+      "value": "FAIL. 5 из 5 ожидаемых FAIL, 3 из 3 ожидаемых PASS/WARN",
+      "limit": "Все ожидаемые исходы и общий FAIL",
+      "pass": true
+    },
+    "calibration_T24a_expected": {
+      "value": "M30 PASS, M16 PASS, Ø80 WARN. Лист 170 мм вне ряда, труба 133 × 25 мм в ряду",
+      "limit": "Три позиции PASS/WARN, оба размера сверены с ГОСТ",
+      "pass": true
+    },
+    "synthetic_tests": {
+      "value": "30 прошли",
+      "limit": "Все границы карточки",
+      "pass": true
+    },
+    "regression": {
+      "value": "271 тест PASS, пропуск CAD закрыт в FreeCADcmd. 4 файла W02 совпадают с HEAD",
+      "limit": "Все прежние тесты PASS, W02 без изменений",
+      "pass": true
+    },
+    "runner": {
+      "value": "Вызов гейта проверен для обоих вариантов входа. Парсер карточки отклоняет `purchased`",
+      "limit": "Раннер принимает путь или список путей из карточки",
+      "pass": false
+    }
+  },
+  "regression": {
+    "pytest_passed_count": 271,
+    "pytest_skipped_count": 1,
+    "pytest_subtests_passed_count": 10,
+    "pytest_failed_count": 0,
+    "freecadcmd_passed_count": 1
+  }
+}
diff --git a/ops/calibration/real_A20.json b/ops/calibration/real_A20.json
new file mode 100644
index 0000000..4dd2270
--- /dev/null
+++ b/ops/calibration/real_A20.json
@@ -0,0 +1,1308 @@
+{
+  "schema": "rev.gate_report/1",
+  "tool": "real_gate",
+  "tool_version": "1.1.0",
+  "input": "ops/calibration/real_A20.yaml",
+  "criteria_version": 9,
+  "criteria_sha256": "fb60e3ea6c4b04d25c711d01b41c4c62dee183e278b311dcf72db08893366473",
+  "overall": "FAIL",
+  "gates": [
+    {
+      "id": "G-REAL",
+      "status": "FAIL",
+      "value": {
+        "PASS": 1,
+        "WARN": 8,
+        "FAIL": 26
+      },
+      "threshold": {
+        "min_samples": 1,
+        "target_samples": 2,
+        "countries": [
+          "RU",
+          "BY",
+          "KZ",
+          "KG",
+          "TJ",
+          "UZ",
+          "CN",
+          "IN",
+          "PK",
+          "IR"
+        ]
+      },
+      "unit": "items",
+      "criteria_ids": [
+        "C-REAL-01",
+        "C-SUP-01"
+      ],
+      "details": {
+        "lists": [
+          {
+            "input": "ops/calibration/real_A20.yaml",
+            "node": "A2-0",
+            "status": "FAIL",
+            "issues": [],
+            "items": [
+              {
+                "index": 0,
+                "id": "pump180",
+                "category": "purchased",
+                "kind": "pump",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "manufacturer",
+                        "reason": "required_field_missing"
+                      }
+                    ],
+                    "country": "CN",
+                    "series": "AH-A4VSO180LR2G/30R-PPB13N00",
+                    "url": "https://accesshydro.ru/catalog/aksialno-porshnevye-nasosy-i-motory/nasosy-ah4vso/nasos-ah-a4vso180lr2g-30r-ppb13n00/",
+                    "supplier": "ООО АксесГидро",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 1,
+                "id": "motor",
+                "category": "purchased",
+                "kind": "motor",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "frame_IEC",
+                    "value": "225S",
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "IEC 60072-1:2022",
+                        "series": "main"
+                      }
+                    ]
+                  },
+                  {
+                    "field": "samples[0].frame_IEC",
+                    "value": "225S",
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "IEC 60072-1:2022",
+                        "series": "main"
+                      }
+                    ]
+                  },
+                  {
+                    "field": "samples[1].frame_IEC",
+                    "value": "200M",
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "IEC 60072-1:2022",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Aikon",
+                    "country": "CN",
+                    "series": "Aikon YE3-225S-4",
+                    "url": "https://dn.ru/elektrodvigateli/obshchepromyshlennye/aikon/ye3-225s/4",
+                    "supplier": "DN.ru",
+                    "params_confirmed": true,
+                    "function_match": true
+                  },
+                  {
+                    "index": 1,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "country",
+                        "reason": "required_field_missing"
+                      }
+                    ],
+                    "manufacturer": "ESQ",
+                    "series": "5АИ200М4",
+                    "url": "https://rospolus.ru/prom_oborudovanie/motors/obsheprom-motors/mtr_0065.html",
+                    "supplier": "Росполюс",
+                    "params_confirmed": false,
+                    "function_match": true
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 2,
+                "id": "spool",
+                "category": "purchased",
+                "kind": "valve_iso4401",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "size_NG",
+                    "value": 25,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 4401:2005",
+                        "series": "main"
+                      }
+                    ]
+                  },
+                  {
+                    "field": "mounting_code",
+                    "status": "PASS",
+                    "allowed_values": [
+                      "4401-08-08-0-05"
+                    ],
+                    "standard": "ISO 4401:2005"
+                  }
+                ],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Beijing Huade",
+                    "country": "CN",
+                    "series": "4WEH25",
+                    "url": "https://indust-group.ru/huade/",
+                    "supplier": "Индастри Групп",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 3,
+                "id": "lc25",
+                "category": "purchased",
+                "kind": "valve_iso7368",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "size_DN",
+                    "value": 25,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 7368:2016",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Beijing Huade",
+                    "country": "CN",
+                    "series": "LC25A20E7XB, крышка LFA25",
+                    "url": "https://www.huade.com.br/wp-content/themes/bombas-hidraulicas/motores-hidraulicos/catalogo/valvulas-elemento-logico/LFA-funcao-direcional.pdf",
+                    "supplier": "ИмпортТехСнаб",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 4,
+                "id": "lc40",
+                "category": "purchased",
+                "kind": "valve_iso7368",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "size_DN",
+                    "value": 40,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 7368:2016",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Beijing Huade",
+                    "country": "CN",
+                    "series": "LC40, LFA40",
+                    "url": "https://www.huade.com.br/wp-content/themes/bombas-hidraulicas/motores-hidraulicos/catalogo/valvulas-elemento-logico/LFA-funcao-direcional.pdf",
+                    "supplier": "ИмпортТехСнаб",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 5,
+                "id": "decompression",
+                "category": "purchased",
+                "kind": "valve_iso7368",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "size_DN",
+                    "value": 40,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 7368:2016",
+                        "series": "main"
+                      }
+                    ]
+                  },
+                  {
+                    "field": "samples[0].size_DN",
+                    "value": 40,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 7368:2016",
+                        "series": "main"
+                      }
+                    ]
+                  },
+                  {
+                    "field": "samples[1].size_DN",
+                    "value": 40,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 7368:2016",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Beijing Huade",
+                    "country": "CN",
+                    "series": "LC40/LFA40, пилот 3/2 и OR8",
+                    "url": "https://www.huade.com.br/wp-content/themes/bombas-hidraulicas/motores-hidraulicos/catalogo/valvulas-elemento-logico/LFA-funcao-direcional.pdf#page=4",
+                    "supplier": "ИмпортТехСнаб и местный подрядчик",
+                    "params_confirmed": false,
+                    "function_match": true
+                  },
+                  {
+                    "index": 1,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Taifeng",
+                    "country": "CN",
+                    "series": "TLCF040-2WRCD",
+                    "url": "https://offer-product.oss-cn-beijing.aliyuncs.com/product/offer/attachment/null/file/subPdf_466761_233328_20230220-095315847.pdf#page=90",
+                    "params_confirmed": false,
+                    "function_match": true
+                  }
+                ],
+                "counted": 2,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "PASS"
+              },
+              {
+                "index": 6,
+                "id": "prefill",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Bell Hydraulics",
+                    "country": "IN",
+                    "series": "SVF-100-21C",
+                    "url": "https://bellhyd.com/products/pre-fill-valve/pre-fill-valves-svfsvf/",
+                    "params_confirmed": false,
+                    "function_match": true
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 7,
+                "id": "priority",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "function_match",
+                        "reason": "excluded"
+                      }
+                    ],
+                    "manufacturer": "Hengli",
+                    "country": "CN",
+                    "series": "HVSP, компенсация расхода",
+                    "url": "https://www.henglihydraulics.com/upload/file/productFile/en/HVSP_EN.pdf#page=6",
+                    "supplier": "Jiangsu Hengli Hydraulic",
+                    "params_confirmed": false,
+                    "function_match": false
+                  }
+                ],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 8,
+                "id": "pilot_small",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 9,
+                "id": "pilot_pumps",
+                "category": "purchased",
+                "kind": "pump",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "country",
+                        "reason": "country_not_eligible"
+                      }
+                    ],
+                    "manufacturer": "Casappa",
+                    "country": "IT",
+                    "series": "Polaris PLP10/10",
+                    "url": "https://www.kamchau.com/ru/product/casappa-plm-plp-gear-pump-motor/",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 10,
+                "id": "circulation",
+                "category": "purchased",
+                "kind": "pump",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 11,
+                "id": "pilot_acc",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "manufacturer",
+                        "reason": "required_field_missing"
+                      }
+                    ],
+                    "country": "CN",
+                    "series": "PED 6/34.5",
+                    "url": "https://accesshydro.ru/catalog/gidravlicheskie-akkumulyatory/gidroakkumulyator-ballonnyy-ped-6-34-5-sb330-6a/",
+                    "supplier": "ООО АксесГидро",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 12,
+                "id": "pilot_block",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "manufacturer",
+                        "reason": "required_field_missing"
+                      }
+                    ],
+                    "country": "CN",
+                    "series": "AH-SAF20M12Y1N210A-S13",
+                    "url": "https://accesshydro.ru/catalog/gidravlicheskie-akkumulyatory/",
+                    "supplier": "ООО АксесГидро",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 13,
+                "id": "filters",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 14,
+                "id": "cooler",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 15,
+                "id": "main_cylinder",
+                "category": "custom_order",
+                "kind": "cylinder",
+                "issues": [
+                  {
+                    "field": "makers",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [
+                  {
+                    "field": "bore_mm",
+                    "value": 274.27,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 250,
+                    "nearest_upper": 280,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  },
+                  {
+                    "field": "rod_mm",
+                    "value": 193.39,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 180,
+                    "nearest_upper": 200,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  },
+                  {
+                    "field": "fast_bore_mm",
+                    "value": 113.14,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 110,
+                    "nearest_upper": 125,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  },
+                  {
+                    "field": "fixed_rod_mm",
+                    "value": 70.71,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 70,
+                    "nearest_upper": 80,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  }
+                ],
+                "rounding_targets_mm": {
+                  "source": "D-GK-52",
+                  "bore_mm": [
+                    280
+                  ],
+                  "rod_mm": [
+                    200
+                  ],
+                  "fixed_rod_mm": [
+                    70
+                  ],
+                  "fast_bore_mm": [
+                    110,
+                    125
+                  ]
+                },
+                "catalog_review": "Ход по каталогу изготовителя",
+                "makers": [
+                  {
+                    "index": 0,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "function_match",
+                        "reason": "excluded"
+                      }
+                    ],
+                    "manufacturer": "ГидроТема",
+                    "url": "https://gidrotema.ru/sfera-deyatelnosti/izgotovlenie-gidrocilindra/",
+                    "params_confirmed": false,
+                    "function_match": false
+                  },
+                  {
+                    "index": 1,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "function_match",
+                        "reason": "excluded"
+                      }
+                    ],
+                    "manufacturer": "Hengli",
+                    "url": "https://www.henglihydraulics.com/en/col494/1473",
+                    "params_confirmed": false,
+                    "function_match": false
+                  }
+                ],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 1,
+                "status": "FAIL"
+              },
+              {
+                "index": 16,
+                "id": "shoe_cylinder",
+                "category": "custom_order",
+                "kind": "cylinder",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "bore_mm",
+                    "value": 90,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 3320:2013",
+                        "series": "additional"
+                      }
+                    ]
+                  },
+                  {
+                    "field": "rod_mm",
+                    "value": 55,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 50,
+                    "nearest_upper": 56,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  }
+                ],
+                "catalog_review": "Ход по каталогу изготовителя",
+                "makers": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "ГидроТема",
+                    "url": "https://gidrotema.ru/sfera-deyatelnosti/izgotovlenie-gidrocilindra/",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 1,
+                "status": "FAIL"
+              },
+              {
+                "index": 17,
+                "id": "gate_cylinder",
+                "category": "custom_order",
+                "kind": "cylinder",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "bore_mm",
+                    "value": 81,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 80,
+                    "nearest_upper": 90,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  },
+                  {
+                    "field": "rod_mm",
+                    "value": 45,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 3320:2013",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "catalog_review": "Ход по каталогу изготовителя",
+                "makers": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "ГидроТема",
+                    "url": "https://gidrotema.ru/sfera-deyatelnosti/izgotovlenie-gidrocilindra/",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 1,
+                "status": "FAIL"
+              },
+              {
+                "index": 18,
+                "id": "main_seals",
+                "category": "custom_order",
+                "kind": "seal",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "dimensions": [],
+                "catalog_review": "Типоразмер уплотнения по каталогу или ISO 5597",
+                "makers": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Спецгидрополимер",
+                    "url": "https://sgpolimer.ru/catalog/uplotneniya-metodom-tocheniya/simmetrichnye-uplotneniya/",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 1,
+                "status": "FAIL"
+              },
+              {
+                "index": 19,
+                "id": "rapid_seals",
+                "category": "custom_order",
+                "kind": "seal",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "dimensions": [],
+                "catalog_review": "Типоразмер уплотнения по каталогу или ISO 5597",
+                "makers": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Спецгидрополимер",
+                    "url": "https://sgpolimer.ru/catalog/uplotneniya-metodom-tocheniya/simmetrichnye-uplotneniya/",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 1,
+                "status": "FAIL"
+              },
+              {
+                "index": 20,
+                "id": "instrumentation",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "ОВЕН",
+                    "country": "RU",
+                    "series": "ПД100-ДИ40,0-171-0,5",
+                    "url": "https://owen.ru/product/datchik_preobrazovatel_izbitochnogo_davleniya_PD100_dlya_nasosov_kotelnykh_vodosnabzheniya/price",
+                    "supplier": "ОВЕН",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 21,
+                "id": "plc",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "ОВЕН",
+                    "country": "RU",
+                    "series": "ПЛК110 [М02]",
+                    "url": "https://owen.ru/pricelist/plc",
+                    "supplier": "ОВЕН",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 22,
+                "id": "starter",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "ОВЕН",
+                    "country": "RU",
+                    "series": "УПП1-37К-В",
+                    "url": "https://owen.ru/uploads/602/kr_upp1_1-ru-131557-1.2.pdf",
+                    "supplier": "ОВЕН",
+                    "params_confirmed": true,
+                    "function_match": true
+                  },
+                  {
+                    "index": 1,
+                    "counted": false,
+                    "issues": [
+                      {
+                        "field": "url",
+                        "reason": "required_field_missing"
+                      },
+                      {
+                        "field": "country",
+                        "reason": "required_field_missing"
+                      }
+                    ],
+                    "manufacturer": "INSTART",
+                    "series": "SSI-37/75-04"
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 23,
+                "id": "oil",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Роснефть",
+                    "country": "RU",
+                    "series": "Gidrotec HLP46 205 л",
+                    "url": "https://www.autoopt.ru/catalog/478676-maslo_gidravlicheskoe_gidrotec_hlp_46_205l180kg_rosneft",
+                    "supplier": "АвтоАльянс",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 24,
+                "id": "rod_makeup",
+                "category": "purchased",
+                "kind": "valve_iso7368",
+                "issues": [],
+                "dimensions": [
+                  {
+                    "field": "size_DN",
+                    "value": 63,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ISO 7368:2016",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "Beijing Huade",
+                    "country": "CN",
+                    "series": "LC63 / LFA63",
+                    "url": "https://www.huade.com.br/wp-content/themes/bombas-hidraulicas/motores-hidraulicos/catalogo/valvulas-elemento-logico/LFA-funcao-direcional.pdf",
+                    "supplier": "ИмпортТехСнаб",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "WARN"
+              },
+              {
+                "index": 25,
+                "id": "bellhousing_and_coupling",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 26,
+                "id": "lines_and_fittings",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 27,
+                "id": "hmi",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [
+                  {
+                    "index": 0,
+                    "counted": true,
+                    "issues": [],
+                    "manufacturer": "ОВЕН",
+                    "country": "RU",
+                    "series": "СП307-Р",
+                    "url": "https://owen.ru/pricelist/plc",
+                    "supplier": "ОВЕН",
+                    "params_confirmed": false
+                  }
+                ],
+                "counted": 1,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 28,
+                "id": "cabinet_and_safety",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "target_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 29,
+                "id": "feed_drive_and_bearings",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 30,
+                "id": "cable_upgrade",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "min_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 31,
+                "id": "network_upgrade",
+                "category": "purchased",
+                "kind": "other",
+                "issues": [
+                  {
+                    "field": "target_params",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 32,
+                "id": "sheet_155",
+                "category": "purchased",
+                "kind": "rolled_plate",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [
+                  {
+                    "field": "thickness_mm",
+                    "value": 155,
+                    "status": "PASS",
+                    "matches": [
+                      {
+                        "standard": "ГОСТ 19903-2015",
+                        "series": "main"
+                      }
+                    ]
+                  }
+                ],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 33,
+                "id": "sheet_200",
+                "category": "purchased",
+                "kind": "rolled_plate",
+                "issues": [
+                  {
+                    "field": "samples",
+                    "reason": "below_minimum"
+                  }
+                ],
+                "dimensions": [
+                  {
+                    "field": "thickness_mm",
+                    "value": 200,
+                    "status": "FAIL",
+                    "reason": "outside_standard_series",
+                    "nearest_lower": 160,
+                    "nearest_upper": null,
+                    "action": "округлить до ряда и пересчитать цикл"
+                  }
+                ],
+                "samples": [],
+                "counted": 0,
+                "min_required": 1,
+                "target_count": 2,
+                "status": "FAIL"
+              },
+              {
+                "index": 34,
+                "id": "nut_M72",
+                "category": "own_make",
+                "kind": "fastener",
+                "issues": [
+                  {
+                    "field": "quantity",
+                    "reason": "required_field_missing"
+                  },
+                  {
+                    "field": "stock.grade",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "dimensions": [
+                  {
+                    "field": "stock.diameter_mm",
+                    "value": null,
+                    "status": "FAIL",
+                    "reason": "required_field_missing"
+                  }
+                ],
+                "status": "FAIL"
+              }
+            ]
+          }
+        ],
+        "supply_rule": "у каждой покупной позиции базы — поставщик РФ или страны ШОС, цена в ₽, дата и срок поставки; санкционные бренды (Rexroth, Parker, Kracht, ABB и т. п.) — только ориентир характеристик с указанным аналогом; позиций без аналога — 0",
+        "standard_series": {
+          "cylinder": "диаметры поршня и штока по ISO 3320 / ГОСТ 6540, ход — по каталогу изготовителя",
+          "seal": "стандартные типоразмеры (ISO 5597 и каталог изготовителя)",
+          "motor": "габарит IEC 60072-1",
+          "valve": "NG по ISO 4401, DN по ISO 7368",
+          "rolled": "сортамент ГОСТ: лист ГОСТ 19903, круг ГОСТ 2590, труба ГОСТ 8732"
+        },
+        "sources": {
+          "ГОСТ 19903-2015": {
+            "url": "https://www.apex-metall.ru/gost/list/gost_19903-2015.pdf#page=5",
+            "accessed_on": "2026-12-05",
+            "page": "2, табл. 1 (PDF 5)"
+          },
+          "ГОСТ 2590-2006": {
+            "url": "https://skkss.kz/sites/default/files/gost_2590-2006_krug.pdf#page=4",
+            "accessed_on": "2026-12-05",
+            "page": "табл. 1, PDF 4–7"
+          },
+          "ГОСТ 6540-68": {
+            "url": "https://files.stroyinf.ru/Data/377/37754.pdf#page=3",
+            "accessed_on": "2026-12-05",
+            "page": "2, табл. 2–3 (PDF 3)"
+          },
+          "ISO 3320:2013": {
+            "url": "https://btpco.com/download/training/ISO%20standards/ISO-3320.pdf#page=8",
+            "accessed_on": "2026-12-05",
+            "page": "2, tables 2–3 (PDF 8)"
+          },
+          "ГОСТ 8732-78": {
+            "url": "https://www.apex-metal.ru/gost/truba/gost_8732-78.pdf#page=2",
+            "accessed_on": "2026-12-05",
+            "page": "табл. 1, PDF 2–6"
+          },
+          "IEC 60072-1:2022": {
+            "url": "https://normadocs.ru/gost_iec_60072-1-2024",
+            "accessed_on": "2026-12-05",
+            "page": "6–7, табл. 1 ГОСТ IEC 60072-1-2024 (IDT)"
+          },
+          "ISO 4401:2005": {
+            "url": "https://www.finotek.com/wp-content/uploads/2019/10/ISO-4401-Standardization-PDF-V.3-Finotek.pdf#page=8",
+            "accessed_on": "2026-12-05",
+            "page": "2–12, § 6.2–6.7 and tables 1–9 (PDF 8–18)"
+          },
+          "ISO 7368:2016": {
+            "url": "https://cdn.standards.iteh.ai/samples/62775/f0776f4120074227ac0c93d702ad6eee/ISO-7368-2016.pdf#page=8",
+            "accessed_on": "2026-12-05",
+            "page": "2–3, § 6.2–6.17 (PDF 8–9)"
+          }
+        }
+      }
+    }
+  ]
+}
diff --git a/ops/calibration/real_A20.yaml b/ops/calibration/real_A20.yaml
new file mode 100644
index 0000000..b789554
--- /dev/null
+++ b/ops/calibration/real_A20.yaml
@@ -0,0 +1,577 @@
+node: A2-0
+accessed_on: '2026-12-05'
+sources:
+- ops/reports/D-OP-39/real_check_A20.md
+- calc/T-1.9e/bom.yaml
+- ops/reports/T-1.9c/RFQ_list.md
+- DECISIONS.md (D-GK-52)
+items:
+- id: pump180
+  quantity: 1
+  category: purchased
+  function: главный насос
+  kind: pump
+  min_params: &id001
+    pressure_bar: 300
+  target_params:
+    displacement_cm3: 180
+    speed_rpm: 1480
+    regulator: LR2G
+  samples:
+  - country: CN
+    series: AH-A4VSO180LR2G/30R-PPB13N00
+    url: https://accesshydro.ru/catalog/aksialno-porshnevye-nasosy-i-motory/nasosy-ah4vso/nasos-ah-a4vso180lr2g-30r-ppb13n00/
+    supplier: ООО АксесГидро
+    params_confirmed: false
+  notes: Изготовитель за маркой АксесГидро не раскрыт по D-OP-39.
+- id: motor
+  quantity: 1
+  category: purchased
+  function: двигатель главного насоса
+  kind: motor
+  frame_IEC: 225S
+  min_params:
+    power_kW: 37
+    voltage_V: 380
+  target_params:
+    power_kW: 37
+    speed_rpm: 1500
+    efficiency_class: IE3
+    mounting: IM B3
+  samples:
+  - manufacturer: Aikon
+    country: CN
+    series: Aikon YE3-225S-4
+    url: https://dn.ru/elektrodvigateli/obshchepromyshlennye/aikon/ye3-225s/4
+    supplier: DN.ru
+    params_confirmed: true
+    frame_IEC: 225S
+    function_match: true
+  - manufacturer: ESQ
+    series: 5АИ200М4
+    url: https://rospolus.ru/prom_oborudovanie/motors/obsheprom-motors/mtr_0065.html
+    supplier: Росполюс
+    frame_IEC: 200M
+    params_confirmed: false
+    function_match: true
+  notes: Страна выпуска ESQ в исходных материалах не указана. При замене требуется сверить присоединение.
+- id: spool
+  quantity: 4
+  category: purchased
+  function: распределители пары, башмака, шибера и ГЦ
+  kind: valve_iso4401
+  size_NG: 25
+  min_params: *id001
+  target_params:
+    size_NG: 25
+    pilot: гидравлический
+  samples:
+  - manufacturer: Beijing Huade
+    country: CN
+    series: 4WEH25
+    url: https://indust-group.ru/huade/
+    supplier: Индастри Групп
+    params_confirmed: false
+- id: lc25
+  quantity: 2
+  category: purchased
+  function: логические вставки с крышками NG25
+  kind: valve_iso7368
+  size_DN: 25
~~~

Полный diff сохранён в ResultBundle.

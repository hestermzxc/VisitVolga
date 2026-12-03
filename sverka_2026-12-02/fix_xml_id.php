<?php
// Командная PHP-строка Битрикса. Используйте файл из папки конкретной сверки.
$dryRun = true;
$plan = <<<'VISITVOLGA_PLAN'
[
{"old": "1396", "members": [{"id": "1396", "target": "1396"}, {"id": "2161", "target": "2161"}]},
{"old": "1712", "members": [{"id": "1712", "target": "1712"}, {"id": "3058", "target": "3058"}]},
{"old": "1947", "members": [{"id": "1947", "target": "1947"}, {"id": "3306", "target": "3306"}]},
{"old": "2230", "members": [{"id": "2230", "target": "2230"}, {"id": "2231", "target": "2231"}]},
{"old": "2273", "members": [{"id": "2273", "target": "2273"}, {"id": "5456", "target": "5456"}]},
{"old": "2281", "members": [{"id": "2281", "target": "2281"}, {"id": "3059", "target": "3059"}]},
{"old": "2876", "members": [{"id": "2876", "target": "2876"}, {"id": "5458", "target": "5458"}]},
{"old": "2928", "members": [{"id": "2991", "target": "2928"}, {"id": "3026", "target": "3026"}, {"id": "3030", "target": "3030"}]},
{"old": "2962", "members": [{"id": "3006", "target": "2962"}, {"id": "3014", "target": "3014"}]},
{"old": "3406", "members": [{"id": "3406", "target": "3406"}, {"id": "3416", "target": "3416"}]},
{"old": "3931", "members": [{"id": "3931", "target": "3931"}, {"id": "5457", "target": "5457"}]},
{"old": "396", "members": [{"id": "396", "target": "396"}, {"id": "2159", "target": "2159"}]},
{"old": "406", "members": [{"id": "406", "target": "406"}, {"id": "5333", "target": "5333"}, {"id": "5463", "target": "5463"}]},
{"old": "4278", "members": [{"id": "4278", "target": "4278"}, {"id": "5455", "target": "5455"}]},
{"old": "4601", "members": [{"id": "4601", "target": "4601"}, {"id": "5287", "target": "5287"}]},
{"old": "4723", "members": [{"id": "4723", "target": "4723"}, {"id": "5381", "target": "5381"}]},
{"old": "4744", "members": [{"id": "4744", "target": "4744"}, {"id": "5386", "target": "5386"}]},
{"old": "4935", "members": [{"id": "4935", "target": "4935"}, {"id": "5331", "target": "5331"}]},
{"old": "5082", "members": [{"id": "5082", "target": "5082"}, {"id": "5387", "target": "5387"}]},
{"old": "5087", "members": [{"id": "5087", "target": "5087"}, {"id": "5335", "target": "5335"}]},
{"old": "5109", "members": [{"id": "5109", "target": "5109"}, {"id": "5121", "target": "5121"}]},
{"old": "5137", "members": [{"id": "5137", "target": "5137"}, {"id": "5459", "target": "5459"}]},
{"old": "5143", "members": [{"id": "5143", "target": "5143"}, {"id": "5334", "target": "5334"}]},
{"old": "5215", "members": [{"id": "5215", "target": "5215"}, {"id": "5332", "target": "5332"}]},
{"old": "5293", "members": [{"id": "5293", "target": "5293"}, {"id": "5294", "target": "5294"}]},
{"old": "5299", "members": [{"id": "5299", "target": "5299"}, {"id": "5300", "target": "5300"}]},
{"old": "5398", "members": [{"id": "5398", "target": "5398"}, {"id": "5399", "target": "5399"}]},
{"old": "5408", "members": [{"id": "5408", "target": "5408"}, {"id": "5409", "target": "5409"}, {"id": "5410", "target": "5410"}]},
{"old": "5460", "members": [{"id": "5460", "target": "5460"}, {"id": "5461", "target": "5461"}, {"id": "5462", "target": "5462"}]},
{"old": "5470", "members": [{"id": "5470", "target": "5470"}, {"id": "5471", "target": "5471"}]},
{"old": "853", "members": [{"id": "853", "target": "853"}, {"id": "2675", "target": "2675"}, {"id": "2691", "target": "2691"}, {"id": "2805", "target": "2805"}]},
{"old": "854", "members": [{"id": "854", "target": "854"}, {"id": "3140", "target": "3140"}]}
]
VISITVOLGA_PLAN;
$groups = json_decode($plan, true);
if (!$groups) { echo "План пуст. Возьмите файл из папки свежей сверки."; return; }
if (!\Bitrix\Main\Loader::includeModule('iblock')) { echo "Модуль iblock недоступен."; return; }

$iblock = (int)CIBlockElement::GetIBlockByID($groups[0]['members'][0]['id']);
if (!$iblock) { echo "Инфоблок не найден. Повторите выгрузку."; return; }
$read = static function ($filter) use ($iblock) {
    $result = CIBlockElement::GetList([], ['IBLOCK_ID' => $iblock] + $filter, false, false, ['ID', 'XML_ID']);
    $rows = [];
    while ($row = $result->Fetch()) { $rows[$row['ID']] = (string)$row['XML_ID']; }
    return $rows;
};
global $DB;
if (!$dryRun) { $DB->StartTransaction(); }
try {
    $live = $read([]);
    $owners = [];
    foreach ($live as $id => $xml) { $owners[$xml][] = $id; }
    $pending = [];
    foreach ($groups as $group) {
        $old = $group['old'];
        $allowed = [];
        foreach ($group['members'] as $member) {
            $id = $member['id'];
            $target = $member['target'];
            $allowed[$id] = true;
            if (!isset($live[$id]) || ($live[$id] !== $old && $live[$id] !== $target)) {
                throw new RuntimeException("Элемент $id изменился или отсутствует.");
            }
            if ($target === $old) { continue; }
            if (array_diff($owners[$target] ?? [], [$id]) || array_diff_key($read(['=XML_ID' => $target]), [$id => true])) {
                throw new RuntimeException("Код $target уже занят.");
            }
            if ($live[$id] !== $target) { $pending[] = [$id, $old, $target]; }
        }
        if (array_diff_key(array_flip($owners[$old] ?? []), $allowed)) {
            throw new RuntimeException("Появился ещё один владелец кода $old.");
        }
    }
    $element = new CIBlockElement;
    foreach ($pending as [$id, $old, $target]) {
        echo htmlspecialchars("$id: $old → $target", ENT_QUOTES, 'UTF-8') . "\n";
        if ($dryRun) { continue; }
        if (($read(['ID' => $id])[$id] ?? null) !== $old || $read(['=XML_ID' => $target])) {
            throw new RuntimeException("Данные изменились перед записью элемента $id.");
        }
        if (!$element->Update($id, ['XML_ID' => $target])) {
            throw new RuntimeException("Ошибка обновления $id: " . $element->LAST_ERROR);
        }
    }
    if (!$dryRun) { $DB->Commit(); }
    echo ($dryRun ? "Пробный запуск. Запланировано замен: " : "План выполнен. Замен: ") . count($pending);
} catch (\Throwable $error) {
    if (!$dryRun) { $DB->Rollback(); }
    echo "Остановлено. " . htmlspecialchars($error->getMessage(), ENT_QUOTES, 'UTF-8') . " Повторите сверку до импорта CSV.";
}

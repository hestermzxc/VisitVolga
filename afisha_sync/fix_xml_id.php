<?php
// Командная PHP-строка Битрикса. Используйте файл из папки конкретной сверки.
$dryRun = true;
$plan = <<<'VISITVOLGA_PLAN'
[]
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

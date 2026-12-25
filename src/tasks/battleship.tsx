import { useState } from "react";
import { invalidResponse } from "../api/errors";
import {
  parseList,
  readNumber,
  readString,
  requiredString,
  type UnknownRecord,
} from "../api/parsing";
import type { PublicStateBase, TaskKind, TaskSceneProps } from "./kind";
import "./battleship.css";

type BattleshipState = PublicStateBase & {
  kind: "battleship";
  size: number;
  columns: string[];
  grid: string[];
  ships: string[][];
  target: "cell" | "row";
  placementRule: string;
};

function parseBattleshipState(
  state: UnknownRecord,
  base: PublicStateBase,
): BattleshipState {
  const size = readNumber(state, "size");
  const difficulty = readNumber(state, "difficulty");
  const columns = parseList(state.columns, (letter) =>
    typeof letter === "string" && /^[А-Я]$/.test(letter) && letter !== "Й"
      ? letter
      : null,
  );
  const grid = parseList(state.grid, (row) =>
    typeof row === "string" && /^[.X]+$/.test(row) ? row : null,
  );
  const ships = parseList(state.ships, (ship) => {
    const rows = parseList(ship, (row) =>
      typeof row === "string" && /^[.#]+$/.test(row) ? row : null,
    );
    return rows?.length &&
      rows.some((row) => row.includes("#")) &&
      rows.every((row) => row.length === rows[0].length)
      ? rows
      : null;
  });
  const target = readString(state, "target");

  if (
    size === undefined ||
    difficulty === undefined ||
    size !== [4, 6, 8, 8, 10][difficulty - 1] ||
    columns?.length !== size ||
    new Set(columns).size !== size ||
    grid?.length !== size ||
    grid.some((row) => row.length !== size) ||
    ships?.length !== (difficulty === 4 ? 3 : 1) ||
    (target !== "row" && target !== "cell") ||
    (target === "row") !== (difficulty === 5)
  ) {
    throw invalidResponse("Сервер вернул некорректное поле морского боя.", state);
  }

  return {
    ...base,
    kind: "battleship",
    size,
    columns,
    grid,
    ships,
    target,
    placementRule: requiredString(state, "правила размещения", "placement_rule"),
  };
}

function Ship({ shape, title }: { shape: string[]; title: string }) {
  const tiles = [...shape.join("")];
  return (
    <figure className="battleship__ship">
      <div
        className="battleship__shape"
        style={{ gridTemplateColumns: `repeat(${shape[0].length}, 13px)` }}
        role="img"
        aria-label={`Форма по строкам: ${shape
          .map((row) => [...row].map((cell) => (cell === "#" ? "■" : "□")).join(" "))
          .join("; ")}`}
      >
        {tiles.map((tile, index) => (
          <span key={index} data-ship={tile === "#"} />
        ))}
      </div>
      <figcaption>{title}</figcaption>
    </figure>
  );
}

function BattleshipScene({
  state,
  canAct,
  onCommand,
}: TaskSceneProps<BattleshipState>) {
  const [selected, setSelected] = useState<string | null>(null);
  const byRow = state.target === "row";
  const multipleShips = state.ships.length > 1;

  return (
    <div className="battleship">
      <div className="battleship__layout">
        <section>
          <h3>Игровое поле {state.size}×{state.size}</h3>
          <table
            className="battleship__board"
            style={{ maxWidth: Math.min(400, 30 + state.size * 46) }}
            aria-label="Игровое поле"
          >
            <thead>
              <tr>
                <td />
                {state.columns.map((letter) => (
                  <th scope="col" key={letter}>{letter}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {state.grid.map((row, i) => {
                const rowAnswer = String(i + 1);
                const canSelectRow = byRow && row.includes(".");
                return (
                  <tr
                    key={i}
                    className={canSelectRow && canAct ? "battleship__row--active" : undefined}
                    data-selected={byRow && rowAnswer === selected}
                    onClick={canSelectRow && canAct ? () => setSelected(rowAnswer) : undefined}
                  >
                    <th scope="row">
                      {canSelectRow ? (
                        <button
                          className="battleship__row-number"
                          type="button"
                          disabled={!canAct}
                          aria-label={`Ряд ${rowAnswer}`}
                          aria-pressed={rowAnswer === selected}
                        >
                          {rowAnswer}
                        </button>
                      ) : rowAnswer}
                    </th>
                    {[...row].map((cell, j) => {
                      const coordinate = `${state.columns[j]}${i + 1}`;
                      const answer = `${i + 1} ${j + 1}`;
                      const blocked = cell === "X";
                      return (
                        <td key={j}>
                          {blocked || byRow ? (
                            <span
                              className="battleship__tile"
                              data-blocked={blocked}
                              aria-label={blocked ? `${coordinate}, обстреляна и пуста` : undefined}
                            >
                              {blocked ? "×" : ""}
                            </span>
                          ) : (
                            <button
                              className="battleship__tile"
                              type="button"
                              disabled={!canAct}
                              aria-label={`Клетка ${coordinate}`}
                              aria-pressed={answer === selected}
                              onClick={() => setSelected(answer)}
                            />
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="battleship__note">× — клетки, в которых точно нет корабля</p>
        </section>

        <section>
          <h3>{multipleShips ? "Возможные типы корабля" : "Форма корабля"}</h3>
          <div className="battleship__ships" data-multiple={multipleShips}>
            {state.ships.map((shape, index) => (
              <Ship key={index} shape={shape} title={multipleShips ? `Тип ${index + 1}` : ""} />
            ))}
          </div>
          <p className="battleship__note">{state.placementRule}</p>
          <button
            className="battleship__submit"
            type="button"
            disabled={!canAct || selected === null}
            onClick={() => onCommand(`/answer ${selected}`)}
          >
            Отправить ответ
          </button>
        </section>
      </div>
    </div>
  );
}

export const battleship: TaskKind<BattleshipState> = {
  parse: parseBattleshipState,
  renderScene: (props) => <BattleshipScene {...props} />,
  answerGuide: ({ state }) => (
    <>
      {state.target === "row" ? "Выберите ряд" : "Выберите клетку"} и нажмите
      «Отправить ответ». В чате можно ввести <code>{state.responseHint}</code>
      {state.target === "cell" ? " (номер строки и номер столбца) или координату В2." : " (номер ряда)."}
    </>
  ),
  answerExample: ({ state }) => state.responseHint,
};

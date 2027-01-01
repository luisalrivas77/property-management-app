// The card kit of the redesign (phase 10 §7.14, mockups 33a–33k): cards, rows, chips, the side
// panel's parts and a small chart. Screens compose these from API answers; the kit holds no
// screen's data and computes no figure (D269). Its colours are the `--kit-*` tokens of
// globals.css, light and dark; its styles are kit.css, every class prefixed `k-`.
export { Button, Buttons, Column, Columns, FigureTiles, LimitLine, TodoList, TodoRow, type FigureTile } from "./actions";
export { Card, CardHead, CardStack, MainCard, type CardLink, type CardVariant } from "./cards";
export { MiniChart, type ChartLabel, type ChartPoint } from "./chart";
export { useKitFormat, type KitFormat } from "./format";
export { Chip, Count, Dot, StatusWord } from "./marks";
export {
  Calc,
  Fn,
  Footnotes,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  YearTable,
  type CalcLine,
  type CalcOp,
  type Footnote,
  type YearRow,
} from "./panel";
export { FigureRow, LinkCard, LinkRow, NoteLine, ProgressRow, RowList } from "./rows";
export {
  Badge,
  Bar,
  BigFigure,
  BudgetBar,
  BudgetBars,
  CategoryBar,
  CardFoot,
  CategoryRow,
  ClosedCategoryRow,
  ClosedComparisonBar,
  CompareTable,
  Fold,
  OneLine,
  PaymentRow,
  PlanBars,
  SectionLabel,
  SetupBox,
  SubCategory,
  ThreeFigures,
  type CompareRow,
  type PlanBar,
  type ThreeFigure,
} from "./figures";
export { ControlRow, SegSwitch, Stepper, Toggle, type SegOption } from "./controls";
export { cx, type Status, type Tone } from "./tone";

import time
import socket
import sys
import string
import threading
import platform
import re
import os
import hashlib
import base64
from queue import Queue, Empty
import subprocess
import random
import html


def get_md5(curpath, engine):
    engine_path = curpath + slash + "engine" + slash + engine
    if os.path.isfile(engine_path):
        fin = open(engine_path, "rb")
        reads = fin.read()
        fin.close()
        if not reads:
            return None
        md5 = hashlib.md5(reads).hexdigest()
        return md5
    else:
        return None


def get_base64(curpath, engine):
    engine_path = curpath + slash + "engine" + slash + engine
    if os.path.isfile(engine_path):
        fin = open(engine_path, "rb")
        reads = fin.read()
        fin.close()
        if not reads:
            return None
        return re.sub(r"\s+", "", base64.b64encode(reads).decode())
    else:
        return None


class Match:
    def __init__(
        self,
        curpath,
        tournament,
        tur_name,
        matchid,
        player1,
        player2,
        round,
        board_size,
        rule,
        opening,
        time_turn,
        time_match,
        tolerance,
        memory,
        real_time_pos,
        real_time_message,
    ):
        self.curpath = curpath
        self.tournament = tournament
        self.tur_name = tur_name
        self.matchid = matchid
        self.player1 = player1
        self.player2 = player2
        self.swapped = False
        self.round = round
        self.group_id = (self.player1[0], self.player2[0], self.round)
        self.board_size = board_size
        self.rule = rule
        self.opening = opening
        self.reverse = opening_reverse(opening)
        self.time_turn = time_turn
        self.time_match = time_match
        self.tolerance = tolerance
        self.memory = memory
        self.real_time_pos = real_time_pos
        self.real_time_message = real_time_message
        self.started = False
        self.result = None
        self.end_with = None
        self.time1 = 0
        self.time2 = 0
        self.move1 = 0
        self.move2 = 0
        self.client = None

    def assign(self, client):
        self.client = client
        self.started = True
        # print(repr(self.player1))
        # print(repr(self.player2))
        client.assign(self)

    def reinit(self):
        self.started = False
        self.result = None
        self.end_with = None
        self.time1 = 0
        self.time2 = 0
        self.move1 = 0
        self.move2 = 0
        self.client = None

    def to_string(self):
        return (
            repr(self.group_id)
            + "\t"
            + repr(self.result)
            + "\t"
            + repr(self.end_with)
            + "\t"
            + repr(self.time1)
            + "\t"
            + repr(self.time2)
            + "\t"
            + repr(self.move1)
            + "\t"
            + repr(self.move2)
        )

    def read_string(self, cur_str):
        (
            cur_group_id,
            self.result,
            self.end_with,
            self.time1,
            self.time2,
            self.move1,
            self.move2,
        ) = list(map(eval, cur_str.split("\t")))
        if self.result != None:
            self.started = True
        else:
            self.started = False


def soft_div(a, b, un):
    if b != 0:
        return str(int(round(a * 1.0 / b))) + un
    else:
        return "-"


class Tournament:
    def __init__(
        self,
        curpath,
        engines,
        engine_ratings,
        rating_diff,
        tur_name,
        board_size,
        rule,
        openings,
        is_tournament,
        time_turn,
        time_match,
        tolerance,
        memory,
        real_time_pos,
        real_time_message,
    ):
        self.curpath = curpath
        self.enginepath = curpath + slash + "engine"
        self.engines = engines
        self.engine_ratings = engine_ratings
        self.rating_diff = rating_diff
        self.short_engines = self.get_short_engines(3)
        print(self.engines)
        print(self.short_engines)
        self.md5s = []
        for engine in self.engines:
            self.md5s.append(get_md5(curpath, engine))
        self.nengines = len(self.engines)
        self.tur_name = tur_name
        self.board_size = board_size
        self.rule = rule
        self.openings = openings
        self.round = len(self.openings)
        self.is_tournament = is_tournament
        self.time_turn = time_turn
        self.time_match = time_match
        self.tolerance = tolerance
        self.memory = memory
        self.real_time_pos = real_time_pos
        self.real_time_message = real_time_message
        self.matches = []
        self.ratings = [(i, None, self.engines[i]) for i in range(self.nengines)]
        self.lresult = [[0, 0, 0] for i in range(self.nengines)]
        self.mresult = [
            [[0, 0, 0] for i in range(self.nengines)] for j in range(self.nengines)
        ]
        self.times = [0 for i in range(self.nengines)]
        self.moves = [0 for i in range(self.nengines)]
        self.games = [0 for i in range(self.nengines)]
        self.timeouts = [0 for i in range(self.nengines)]
        self.crashes = [0 for i in range(self.nengines)]
        self.wins = [[0, 0] for i in range(self.nengines)]
        self.losses = [[0, 0] for i in range(self.nengines)]
        self.draws = [[0, 0] for i in range(self.nengines)]
        self.valids = [True for i in range(self.nengines)]
        matchcount = 0
        for i in range(self.round):
            if self.is_tournament:
                for j in range(self.nengines):
                    for k in range(self.nengines):
                        if j < k:
                            if self.rating_diff > 0:
                                rating_1 = self.engine_ratings[j]
                                rating_2 = self.engine_ratings[k]
                                if (
                                    rating_1 > 0
                                    and rating_2 > 0
                                    and abs(rating_1 - rating_2) >= self.rating_diff
                                ):
                                    continue
                            player1 = (j, self.engines[j], self.md5s[j])
                            player2 = (k, self.engines[k], self.md5s[k])
                            cur_match = Match(
                                curpath,
                                self,
                                tur_name,
                                matchcount,
                                player1,
                                player2,
                                i,
                                board_size,
                                rule,
                                openings[i],
                                time_turn,
                                time_match,
                                tolerance,
                                memory,
                                real_time_pos,
                                real_time_message,
                            )
                            self.matches.append(cur_match)
                            matchcount += 1
                            cur_match = Match(
                                curpath,
                                self,
                                tur_name,
                                matchcount,
                                player2,
                                player1,
                                i,
                                board_size,
                                rule,
                                openings[i],
                                time_turn,
                                time_match,
                                tolerance,
                                memory,
                                real_time_pos,
                                real_time_message,
                            )
                            self.matches.append(cur_match)
                            matchcount += 1
            else:
                for k in range(1, self.nengines):
                    player1 = (0, self.engines[0], self.md5s[0])
                    player2 = (k, self.engines[k], self.md5s[k])
                    cur_match = Match(
                        curpath,
                        self,
                        tur_name,
                        matchcount,
                        player1,
                        player2,
                        i,
                        board_size,
                        rule,
                        openings[i],
                        time_turn,
                        time_match,
                        tolerance,
                        memory,
                        real_time_pos,
                        real_time_message,
                    )
                    self.matches.append(cur_match)
                    matchcount += 1
                    cur_match = Match(
                        curpath,
                        self,
                        tur_name,
                        matchcount,
                        player2,
                        player1,
                        i,
                        board_size,
                        rule,
                        openings[i],
                        time_turn,
                        time_match,
                        tolerance,
                        memory,
                        real_time_pos,
                        real_time_message,
                    )
                    self.matches.append(cur_match)
                    matchcount += 1
        self.nmatches = len(self.matches)
        self.leftmatches = self.nmatches
        self.load_state()
        self.save_state()
        self.statistics()
        self.print_table()
        self.print_statistics()

    def get_short_engines(self, len_name):
        engines = self.engines[:]
        for i in range(len(engines)):
            engines[i] = engines[i].rsplit(".", 1)[0]
        short_engines = {}
        for engine in engines:
            if len(engine) >= len_name:
                short_engines[engine] = (engine[:len_name], len_name - 1)
            else:
                short_engines[engine] = (engine, len(engine) - 1)
        while True:
            revert_map = {}
            for engine, short_engine in short_engines.items():
                short_engine, pos = short_engine
                if short_engine not in revert_map.keys():
                    revert_map[short_engine] = []
                revert_map[short_engine].append((engine, pos))
            flag = False
            for short_engine, engines in revert_map.items():
                if len(engines) >= 2:
                    for engine, pos in engines:
                        if pos < len(engine) - 1:
                            flag = True
            if not flag:
                break
            for short_engine, engines in revert_map.items():
                minpos = 1024
                maxpos = -1
                for engine, pos in engines:
                    minpos = min(minpos, pos)
                    maxpos = max(maxpos, pos)
            flag = False
            for short_engine, engines in revert_map.items():
                if len(engines) <= 1:
                    continue
                for engine, pos in engines:
                    if pos < len(engine) - 1 and (pos > minpos or minpos == maxpos):
                        pos += 1
                        short_engines[engine] = (
                            engine[: len_name - 1] + engine[pos],
                            pos,
                        )
                        flag = True
            if not flag:
                break
        ret_short_engines = {}
        for engine, short_engine in short_engines.items():
            ret_short_engines[engine] = short_engine[0]
        return ret_short_engines

    def statistics(self):
        self.times = [0 for i in range(self.nengines)]
        self.moves = [0 for i in range(self.nengines)]
        self.games = [0 for i in range(self.nengines)]
        self.timeouts = [0 for i in range(self.nengines)]
        self.crashes = [0 for i in range(self.nengines)]
        self.wins = [[0, 0] for i in range(self.nengines)]
        self.losses = [[0, 0] for i in range(self.nengines)]
        self.draws = [[0, 0] for i in range(self.nengines)]
        self.valids = [True for i in range(self.nengines)]
        for match in self.matches:
            if match.result != None:
                player1 = match.player1[0]
                player2 = match.player2[0]
                self.times[player1] += match.time1
                self.times[player2] += match.time2
                self.moves[player1] += match.move1
                self.moves[player2] += match.move2
                self.games[player1] += 1
                self.games[player2] += 1
                if match.end_with == 2:
                    if match.result == 1:
                        self.timeouts[player2] += 1
                    elif match.result == 2:
                        self.timeouts[player1] += 1
                elif match.end_with == 3 or match.end_with == 4:
                    if match.result == 1:
                        self.crashes[player2] += 1
                    elif match.result == 2:
                        self.crashes[player1] += 1
                if not match.reverse ^ match.swapped:
                    if match.result == 1:
                        self.wins[player1][0] += 1
                        self.losses[player2][1] += 1
                    elif match.result == 2:
                        self.wins[player2][1] += 1
                        self.losses[player1][0] += 1
                    else:
                        self.draws[player1][0] += 1
                        self.draws[player2][1] += 1
                else:
                    if match.result == 1:
                        self.wins[player1][1] += 1
                        self.losses[player2][0] += 1
                    elif match.result == 2:
                        self.wins[player2][0] += 1
                        self.losses[player1][1] += 1
                    else:
                        self.draws[player1][1] += 1
                        self.draws[player2][0] += 1
        for i in range(self.nengines):
            if (
                self.games[i] > 0
                and (self.timeouts[i] + self.crashes[i]) * 1.0 / self.games[i] > 0.1
            ):
                self.valids[i] = False

    def generate_pgn(self):
        result_path = self.curpath + slash + "result" + slash + tur_name
        pgn_file = result_path + slash + "result.pgn"
        fout = open(pgn_file, "w")
        nmatches = 0
        for match in self.matches:
            if match.result != None:
                if (
                    self.valids[match.player1[0]] == False
                    or self.valids[match.player2[0]] == False
                ):
                    continue
                fout.write(
                    '[White "'
                    + str(match.player1[0])
                    + "#"
                    + match.player1[1].rsplit(".", 1)[0]
                    + '"]\n'
                )
                fout.write(
                    '[Black "'
                    + str(match.player2[0])
                    + "#"
                    + match.player2[1].rsplit(".", 1)[0]
                    + '"]\n'
                )
                if match.result == 1:
                    cur_result = "1-0"
                elif match.result == 2:
                    cur_result = "0-1"
                else:
                    cur_result = "1/2-1/2"
                fout.write('[Result "' + cur_result + '"]\n')
                fout.write("\n")
                fout.write("1. d4 d5 " + cur_result + "\n")
                fout.write("\n")
                nmatches += 1
        fout.close()
        if nmatches > 0:
            return True
        else:
            return False

    def compute_elo(self):
        result_path = self.curpath + slash + "result" + slash + tur_name
        ratings = []
        if self.generate_pgn():
            bayeselo_exe = self.curpath + slash + "bayeselo.exe"
            p = subprocess.Popen(
                [bayeselo_exe],
                bufsize=1048576,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                universal_newlines=True,
            )
            pin, pout = p.stdin, p.stdout
            pin.write("readpgn " + result_path + slash + "result.pgn\n")
            pin.flush()
            pin.write("elo\n")
            pin.flush()
            pin.write("offset 1600\n")
            pin.flush()
            pin.write("mm\n")
            pin.flush()
            pin.write("exactdist\n")
            pin.flush()
            pin.write("ratings >" + result_path + slash + "ratings.txt\n")
            pin.flush()
            pin.write("los 0 200 4 >" + result_path + slash + "los.txt\n")
            pin.flush()
            pin.write("x\n")
            pin.flush()
            pin.write("x\n")
            pin.flush()
            p.wait()
            fin = open(result_path + slash + "ratings.txt", "r")
            reads = fin.readline()
            while True:
                reads = fin.readline()
                if not reads:
                    break
                reads = reads.strip()
                reads = re.split(r"\s+", reads)
                ratings.append(
                    (
                        int(reads[1].split("#", 1)[0]),
                        int(reads[2]),
                        reads[1].split("#", 1)[1],
                        int(reads[4]),
                    )
                )
            fin.close()
        inratings = [False for i in range(self.nengines)]
        for engine_id, rating, engine_name, rating_m in ratings:
            inratings[engine_id] = True
        for i in range(self.nengines):
            if not inratings[i]:
                ratings.append((i, None, self.engines[i].rsplit(".", 1)[0], None))
        self.ratings = ratings

    @staticmethod
    def _format_score_cell(
        wins, losses, draws, title, css_class=None, reserve_draw_line=False
    ):
        escaped_title = html.escape(title, quote=True)
        attrs = []
        if css_class:
            attrs.append('class="' + css_class + '"')
        attrs.append('title="' + escaped_title + '"')
        attr_str = " ".join(attrs)
        wl_style = "line-height:1.08"
        if css_class == "dash unplayed":
            wl_style += ";color:#888"
        content = (
            '<DIV class="wl" style="'
            + wl_style
            + '">'
            + str(wins)
            + ":"
            + str(losses)
            + "</DIV>"
        )
        if draws > 0:
            content += (
                '<DIV class="dr" style="font-size:0.72em;line-height:1.0;opacity:0.75;margin-top:1px">='
                + str(draws)
                + "</DIV>"
            )
        elif reserve_draw_line:
            content += (
                '<DIV class="dr" aria-hidden="true" style="font-size:0.72em;line-height:1.0;margin-top:1px">&nbsp;</DIV>'
            )
        return "<TD " + attr_str + ">" + content + "</TD>"

    def print_table(self):
        result_path = self.curpath + slash + "result" + slash + tur_name
        self.compute_elo()
        fout = open(result_path + slash + "_table.html", "w", encoding="utf-8")
        fout.write(
            "<HTML>\n<HEAD>\n"
            '<META charset="utf-8">\n'
            "<TITLE>Piskvork tournament result</TITLE>\n"
            '<LINK href="piskvork.css" type=text/css rel=stylesheet>\n'
            "<STYLE>\n"
            "table.result td { vertical-align: middle; font-variant-numeric: tabular-nums; }\n"
            "table.result td.unplayed { color: #888; }\n"
            "table.result .wl { line-height: 1.08; }\n"
            "table.result .dr { font-size: 0.72em; line-height: 1.0; opacity: 0.75; margin-top: 1px; }\n"
            "table.result tfoot td { border: none; background: transparent; text-align: left; font-size: 11px; color: #555; padding: 4px 2px 0; }\n"
            "</STYLE>\n"
            "</HEAD>\n"
        )
        fout.write("<BODY>\n")
        fout.write('<TABLE border=1 class="result">\n')
        # fout.write("<LINK href=\"http://gomocup.org/wp-content/tournaments/tables/piskvork.css\" type=text/css rel=stylesheet/>\n")
        fout.write("<TBODY align=center>\n")
        fout.write("<TR><TH>#</TH><TH>Name</TH><TH>Elo</TH><TH>Total</TH>")
        cur_rank = 0
        for engine_id, rating, engine_name, rating_m in self.ratings:
            cur_rank += 1
            cur_name = engine_name
            short_name = self.short_engines[cur_name]
            # short_name = cur_name[:min(3, len(cur_name))]
            fout.write(
                "<TH><NUM>"
                + str(cur_rank)
                + "</NUM><BR/><NAME>"
                + html.escape(short_name)
                + "</NAME></TH>"
            )
        fout.write("</TR>\n")
        cur_rank = 0
        for engine_id, rating, engine_name, rating_m in self.ratings:
            cur_rank += 1
            cur_name = engine_name
            cur_lresult = self.lresult[engine_id]
            if rating == None:
                rating_str = "-"
            else:
                rating_str = str(rating)
            total_games = cur_lresult[0] + cur_lresult[1] + cur_lresult[2]
            total_title = (
                cur_name
                + " total: "
                + str(cur_lresult[0])
                + "W "
                + str(cur_lresult[1])
                + "L "
                + str(cur_lresult[2])
                + "D ("
                + str(total_games)
                + " games)"
            )
            row_has_draws = cur_lresult[2] > 0
            fout.write(
                "<TR><TD><NUM>"
                + str(cur_rank)
                + "</NUM></TD><TD><NAME>"
                + html.escape(cur_name)
                + "</NAME></TD><TD>"
                + rating_str
                + "</TD>"
                + self._format_score_cell(
                    cur_lresult[0],
                    cur_lresult[1],
                    cur_lresult[2],
                    total_title,
                    reserve_draw_line=row_has_draws,
                )
            )
            for engine_id_2, rating_2, engine_name_2, rating_m_2 in self.ratings:
                if engine_id == engine_id_2:
                    fout.write('<TD class="dash">-</TD>')
                else:
                    cur_mresult = self.mresult[engine_id][engine_id_2]
                    wins, losses, draws = cur_mresult[0], cur_mresult[1], cur_mresult[2]
                    match_games = wins + losses + draws
                    if match_games == 0:
                        css_class = "dash unplayed"
                        match_title = cur_name + " vs " + engine_name_2 + ": not played"
                    else:
                        winf = wins - losses
                        if winf > 0:
                            css_class = "win"
                        elif winf == 0:
                            css_class = "draw"
                        else:
                            css_class = "loss"
                        match_title = (
                            cur_name
                            + " vs "
                            + engine_name_2
                            + ": "
                            + str(wins)
                            + "W "
                            + str(losses)
                            + "L "
                            + str(draws)
                            + "D ("
                            + str(match_games)
                            + " games)"
                        )
                    fout.write(
                        self._format_score_cell(
                            wins,
                            losses,
                            draws,
                            match_title,
                            css_class,
                            reserve_draw_line=row_has_draws,
                        )
                    )
            fout.write("</TR>\n")
        fout.write("</TBODY>\n")
        colspan = 4 + len(self.ratings)
        fout.write(
            "<TFOOT><TR><TD colspan=\""
            + str(colspan)
            + '" style="border:none;background:transparent;text-align:left;font-size:11px;color:#555;padding:4px 2px 0;">'
            "W:L = Wins:Losses &nbsp;|&nbsp; =D = Draws (shown when &gt; 0; hover cell for details)"
            "</TD></TR></TFOOT>\n"
        )
        fout.write("</TABLE>\n</BODY>\n</HTML>\n")
        fout.close()
        ssh_upload(result_path + slash + "_table.html", False)

    def print_statistics(self):
        result_path = self.curpath + slash + "result" + slash + tur_name
        fout = open(result_path + slash + "_result.txt", "w")
        cur_rank = 0
        for engine_id, rating, engine_name, rating_m in self.ratings:
            cur_rank += 1
            if not rating:
                rating = "-"
            fout.write(str(cur_rank) + ". " + engine_name + " " + str(rating) + "\n")
            fout.write(
                "    wins: "
                + str(self.wins[engine_id][0])
                + "+"
                + str(self.wins[engine_id][1])
                + ", "
            )
            fout.write(
                "losses: "
                + str(self.losses[engine_id][0])
                + "+"
                + str(self.losses[engine_id][1])
                + ", "
            )
            fout.write(
                "draws: "
                + str(self.draws[engine_id][0])
                + "+"
                + str(self.draws[engine_id][1])
                + "\n"
            )
            fout.write(
                "    timeouts: "
                + str(self.timeouts[engine_id])
                + ", "
                + "errors: "
                + str(self.crashes[engine_id])
                + ", "
                + "total games: "
                + str(self.games[engine_id])
                + "\n"
            )
            fout.write(
                "    time/game: "
                + soft_div(self.times[engine_id], self.games[engine_id] * 1000, "s")
                + ", "
                + "time/turn: "
                + soft_div(self.times[engine_id], self.moves[engine_id], "ms")
                + ", "
                + "move/game: "
                + soft_div(self.moves[engine_id], self.games[engine_id], "")
                + "\n"
            )
            fout.write("\n")
        fout.close()
        ssh_upload(result_path + slash + "_result.txt", False)

    def assign_match(self, client):
        inv_ratings = {}
        for engine_id, rating, engine_name, rating_m in self.ratings:
            inv_ratings[engine_id] = rating

        # Gather live concurrency and progress stats so parallel boards stay
        # diverse, all pairs progress round-by-round, return games follow
        # closely, and each round builds toward its closest/top matchups.
        active_pair = {}
        active_engine = {}
        pair_round_done = {}
        pair_round_active = {}
        eng_round_started = {}
        for match in self.matches:
            p1 = match.player1[0]
            p2 = match.player2[0]
            pair = (p1, p2) if p1 < p2 else (p2, p1)
            pair_round = (pair, match.round)
            if match.started:
                key1 = (p1, match.round)
                key2 = (p2, match.round)
                eng_round_started[key1] = eng_round_started.get(key1, 0) + 1
                eng_round_started[key2] = eng_round_started.get(key2, 0) + 1
                if match.result is None:
                    active_pair[pair] = active_pair.get(pair, 0) + 1
                    active_engine[p1] = active_engine.get(p1, 0) + 1
                    active_engine[p2] = active_engine.get(p2, 0) + 1
                    pair_round_active[pair_round] = (
                        pair_round_active.get(pair_round, 0) + 1
                    )
                else:
                    pair_round_done[pair_round] = pair_round_done.get(pair_round, 0) + 1

        best_key = None
        best_ind = -1
        has_match_left = False
        for i in range(self.nmatches):
            match = self.matches[i]
            if not match.started:
                has_match_left = True
                player1 = match.player1[0]
                player2 = match.player2[0]
                is_black = False
                for blacklist_engine in client.blacklist:
                    if (
                        blacklist_engine.lower() in match.player1[1].lower()
                        or blacklist_engine.lower() in match.player2[1].lower()
                    ):
                        is_black = True
                        break
                if is_black:
                    continue

                pair = (player1, player2) if player1 < player2 else (player2, player1)
                pair_round = (pair, match.round)
                is_return_game = (
                    pair_round_done.get(pair_round, 0) == 1
                    and pair_round_active.get(pair_round, 0) == 0
                )
                wave = eng_round_started.get(
                    (player1, match.round), 0
                ) + eng_round_started.get((player2, match.round), 0)

                elo1 = inv_ratings.get(player1)
                elo2 = inv_ratings.get(player2)
                if elo1 is None or elo2 is None:
                    rated_flag = 0
                    neg_elo_diff = 0
                    elo_sum = 0
                else:
                    rated_flag = 1
                    neg_elo_diff = -abs(elo1 - elo2)
                    elo_sum = elo1 + elo2

                pair_shuffle = (pair[0] * 37 + pair[1] * 73 + match.round * 131) % 997
                cur_key = (
                    active_pair.get(pair, 0),
                    active_engine.get(player1, 0) + active_engine.get(player2, 0),
                    0 if is_return_game else 1,
                    match.round,
                    wave,
                    rated_flag,
                    neg_elo_diff,
                    elo_sum,
                    pair_shuffle,
                    match.matchid,
                )
                if best_key is None or cur_key < best_key:
                    best_key = cur_key
                    best_ind = i
        if best_ind < 0:
            if has_match_left:
                return 1
            else:
                return 0
        else:
            self.matches[best_ind].assign(client)
            return 2

    def save_state(self):
        result_path = self.curpath + slash + "result" + slash + tur_name
        state_path = result_path + slash + "state.txt"
        fout = open(state_path, "w")
        for match in self.matches:
            fout.write(match.to_string() + "\n")
        fout.close()

    def load_state(self):
        result_path = self.curpath + slash + "result" + slash + tur_name
        state_path = result_path + slash + "state.txt"
        try:
            fin = open(state_path, "r")
        except:
            return
        # Read all existing state lines into a dict keyed by group_id.
        # This allows new engines appended to the tournament config to be
        # handled gracefully: their matches simply won't be found in the
        # dict and will remain in the default unplayed state.
        state_dict = {}
        for line in fin:
            line = line.strip()
            if not line:
                continue
            try:
                group_id = eval(line.split("\t")[0])
                state_dict[group_id] = line
            except Exception:
                pass
        fin.close()
        leftmatches = 0
        for match in self.matches:
            if match.group_id in state_dict:
                match.read_string(state_dict[match.group_id])
                if match.result is None:
                    leftmatches += 1
            else:
                # Match not present in saved state (e.g. newly added engine).
                leftmatches += 1
        self.leftmatches = leftmatches
        self.restore_result()

    def restore_result(self):
        for match in self.matches:
            player1 = match.player1[0]
            player2 = match.player2[0]
            if match.result != None:
                if match.result == 1:
                    self.lresult[player1][0] += 1
                    self.lresult[player2][1] += 1
                    self.mresult[player1][player2][0] += 1
                    self.mresult[player2][player1][1] += 1
                elif match.result == 2:
                    self.lresult[player1][1] += 1
                    self.lresult[player2][0] += 1
                    self.mresult[player1][player2][1] += 1
                    self.mresult[player2][player1][0] += 1
                else:
                    self.lresult[player1][2] += 1
                    self.lresult[player2][2] += 1
                    self.mresult[player1][player2][2] += 1
                    self.mresult[player2][player1][2] += 1


def cmp_result(result1, result2):
    win1 = result1[1][0] * 1.0 + result1[1][2] * 0.5
    loss1 = result1[1][1] * 1.0 + result1[1][2] * 0.5
    win2 = result2[1][0] * 1.0 + result2[1][2] * 0.5
    loss2 = result2[1][1] * 1.0 + result2[1][2] * 0.5
    if loss1 > 0 and loss2 > 0:
        ret = win1 / loss1 - win2 / loss2
        if ret > 0:
            return 1
        elif ret < 0:
            return -1
        else:
            return 0
    elif loss1 == 0 and loss2 > 0:
        return 1
    elif loss1 > 0 and loss2 == 0:
        return -1
    else:
        return int(win1 - win2)


def extend_pos(pos, board_size, player1, player2):
    return (
        "Piskvorky "
        + str(board_size)
        + "x"
        + str(board_size)
        + ", 11:11, 0\n"
        + pos
        + player1
        + "\n"
        + player2
        + "\n"
        + "-1\n"
    )


def parse_pos(pos, opening):
    len_opening = opening_length(opening)
    spos = pos.strip()
    if spos:
        times = list(map(lambda x: int(x.split(",")[-1]), pos.strip().split("\n")))[
            len_opening:
        ]
    else:
        times = []
    len_times = len(times)
    times1 = times[0::2]
    times2 = times[1::2]
    time1 = sum(times1)
    time2 = sum(times2)
    move1 = len(times1)
    move2 = len(times2)
    return (time1, time2, move1, move2)


class Client_state:
    def __init__(self, curpath, addr):
        self.curpath = curpath
        self.addr = addr
        self.active = False
        self.matchid = None
        self.match = None
        self.tournament = None
        self.started = False
        self.ended = False
        self.ended_all = False
        self.active_time = None
        self.time_match = None
        self.ask = None
        self.has_player1 = None
        self.has_player2 = None
        self.sent_real_time_pos = None
        self.sent_real_time_message = None
        self.tmp_pos = None
        self.cur_pos = None
        self.tmp_message = None
        self.cur_message = None
        self.blacklist = None

    def assign(self, match):
        self.active = True
        self.matchid = match.matchid
        self.match = match
        self.tournament = match.tournament
        self.started = False
        self.active_time = time.time()
        self.time_match = match.time_match
        self.ask = None
        self.has_player1 = None
        self.has_player2 = None
        self.sent_real_time_pos = False
        self.sent_real_time_message = False
        self.tmp_pos = None
        self.cur_pos = None
        self.tmp_message = None
        self.cur_message = None
        outstr = (
            "Game " + str(self.match.group_id) + " started on Client " + self.addr + "."
        )
        print_log(outstr)

    def end(self, pos, message, result, end_with):
        pos = base64.b64decode(pos).decode()
        pos = opening_pos2psq(self.match.opening) + pos
        message = base64.b64decode(message).decode()
        result_raw = int(result)
        result = result_raw
        if result > 0:
            if opening_reverse(self.match.opening) ^ self.match.swapped:
                result = 3 - result
        end_with = int(end_with)
        round = self.match.round
        player1 = self.match.player1
        player2 = self.match.player2
        tur_name = self.match.tur_name
        pos_name = (
            str(round)
            + "_"
            + str(player1[0])
            + "_"
            + str(player2[0])
            + "_"
            + str(result_raw)
            + ".psq"
        )
        result_path = self.curpath + slash + "result" + slash + tur_name
        pos_path = result_path + slash + pos_name
        fpos = open(pos_path, "w")
        if not (self.match.reverse ^ self.match.swapped):
            fpos.write(
                extend_pos(
                    pos,
                    self.match.board_size,
                    self.match.player1[1],
                    self.match.player2[1],
                )
            )
        else:
            fpos.write(
                extend_pos(
                    pos,
                    self.match.board_size,
                    self.match.player2[1],
                    self.match.player1[1],
                )
            )
        if self.match.swapped and result > 0:
            show_result = 3 - result
        else:
            show_result = result
        fpos.write(str(show_result) + "," + self.tournament.tur_name + "\n")
        fpos.close()
        if upload_offline_result:
            ssh_upload(pos_path, False)
        fmessage = open(result_path + slash + "message.txt", "a", encoding="utf-8")
        fmessage.write(message)
        fmessage.write("\n--> " + pos_path + "\n\n")
        fmessage.close()
        # ssh_upload(result_path + slash + 'message.txt', False)
        self.match.result = result
        self.match.end_with = end_with
        self.match.time1, self.match.time2, self.match.move1, self.match.move2 = (
            parse_pos(pos, self.match.opening)
        )
        cur_tur = self.tournament
        player1_id = player1[0]
        player2_id = player2[0]
        if result == 1:
            cur_tur.lresult[player1_id][0] += 1
            cur_tur.lresult[player2_id][1] += 1
            cur_tur.mresult[player1_id][player2_id][0] += 1
            cur_tur.mresult[player2_id][player1_id][1] += 1
        elif result == 2:
            cur_tur.lresult[player1_id][1] += 1
            cur_tur.lresult[player2_id][0] += 1
            cur_tur.mresult[player1_id][player2_id][1] += 1
            cur_tur.mresult[player2_id][player1_id][0] += 1
        else:
            cur_tur.lresult[player1_id][2] += 1
            cur_tur.lresult[player2_id][2] += 1
            cur_tur.mresult[player1_id][player2_id][2] += 1
            cur_tur.mresult[player2_id][player1_id][2] += 1

        outstr = (
            "Game "
            + str(self.match.group_id)
            + " finished on Client "
            + self.addr
            + "."
        )
        print_log(outstr)

        self.active = False
        self.matchid = None
        self.match = None
        self.started = False
        self.ended = True
        self.active_time = None
        self.time_match = None
        self.ask = None
        self.has_player1 = None
        self.has_player2 = None
        self.sent_real_time_pos = None
        self.sent_real_time_message = None
        self.tmp_pos = None
        self.cur_pos = None
        self.tmp_message = None
        self.cur_message = None

        self.tournament.save_state()
        self.tournament.statistics()
        self.tournament.print_table()
        self.tournament.print_statistics()

        cur_tur.leftmatches -= 1
        if cur_tur.leftmatches == 0:
            return True
        else:
            return False

    def save_pos(self, pos):
        pos = base64.b64decode(pos).decode()
        if not self.cur_pos:
            self.cur_pos = opening_pos2psq(self.match.opening) + pos
        else:
            self.cur_pos = self.cur_pos + pos
        pos_name = (
            self.addr.replace(".", "_").replace(":", "_")
            + "_"
            + self.match.tur_name
            + ".psq"
        )
        tmp_path = self.curpath + slash + "result" + slash + "tmp"
        if os.path.exists(tmp_path):
            if not os.path.isdir(tmp_path):
                os.remove(tmp_path)
                os.makedirs(tmp_path)
        else:
            os.makedirs(tmp_path)
        pos_path = tmp_path + slash + pos_name
        fpos = open(pos_path, "w")
        if not (self.match.reverse ^ self.match.swapped):
            fpos.write(
                extend_pos(
                    self.cur_pos,
                    self.match.board_size,
                    self.match.player1[1],
                    self.match.player2[1],
                )
            )
        else:
            fpos.write(
                extend_pos(
                    self.cur_pos,
                    self.match.board_size,
                    self.match.player2[1],
                    self.match.player1[1],
                )
            )
        fpos.close()
        if random.random() < upload_ratio:
            ssh_upload(pos_path, True)

    def save_message(self, message):
        message = base64.b64decode(message)
        if not self.cur_message:
            self.cur_message = message
        else:
            self.cur_message = self.cur_message + message
        message_name = self.addr.replace(".", "_").replace(":", "_") + ".txt"
        tmp_path = self.curpath + slash + "result" + slash + "tmp"
        if os.path.exists(tmp_path):
            if not os.path.isdir(tmp_path):
                os.remove(tmp_path)
                os.makedirs(tmp_path)
        else:
            os.makedirs(tmp_path)
        message_path = tmp_path + slash + message_name
        fmessage = open(message_path, "w")
        fmessage.write(self.cur_message)
        fmessage.close()
        # ssh_upload(message_path, True)

    def process(self, output_queue):
        if self.active:
            if self.has_player1 == None:
                self.ask = "player1"
                output_queue.put((self.addr, "engine exist " + self.match.player1[2]))
            elif self.has_player1 == False:
                self.ask = "player1"
                output_queue.put(
                    (
                        self.addr,
                        "engine send "
                        + base64.b64encode(self.match.player1[1].encode()).decode()
                        + " "
                        + get_base64(self.curpath, self.match.player1[1]),
                    )
                )
            elif self.has_player2 == None:
                self.ask = "player2"
                output_queue.put((self.addr, "engine exist " + self.match.player2[2]))
            elif self.has_player2 == False:
                self.ask = "player2"
                output_queue.put(
                    (
                        self.addr,
                        "engine send "
                        + base64.b64encode(self.match.player2[1].encode()).decode()
                        + " "
                        + get_base64(self.curpath, self.match.player2[1]),
                    )
                )
            elif self.sent_real_time_pos == False:
                self.ask = "real_time_pos"
                if self.match.real_time_pos == True:
                    output_queue.put((self.addr, "set real_time_pos 1"))
                else:
                    output_queue.put((self.addr, "set real_time_pos 0"))
            elif self.sent_real_time_message == False:
                self.ask = "real_time_message"
                if self.match.real_time_message == True:
                    output_queue.put((self.addr, "set real_time_message 1"))
                else:
                    output_queue.put((self.addr, "set real_time_message 0"))
            elif self.tmp_pos != None:
                if tmp_pos.strip() == "swap":
                    self.match.swapped = True
                else:
                    self.save_pos(self.tmp_pos)
                self.tmp_pos = None
                output_queue.put((self.addr, "received"))
            elif self.tmp_message != None:
                self.save_message(self.tmp_message)
                self.tmp_message = None
                output_queue.put((self.addr, "received"))
            elif not self.started:
                self.ask = "match"
                output_queue.put(
                    (
                        self.addr,
                        "match new "
                        + self.match.player1[2]
                        + " "
                        + self.match.player2[2]
                        + " "
                        + self.match.time_turn
                        + " "
                        + self.match.time_match
                        + " "
                        + self.match.rule
                        + " "
                        + self.match.tolerance
                        + " "
                        + self.match.opening
                        + " "
                        + self.match.board_size
                        + " "
                        + self.match.memory,
                    )
                )
        else:
            if self.blacklist is None:
                self.ask = "blacklist"
                output_queue.put((self.addr, "blacklist"))
            elif self.ended:
                self.ask = None
                output_queue.put((self.addr, "ok"))
                assign_match_result = self.tournament.assign_match(self)
                if assign_match_result == 2:
                    self.process(output_queue)
                else:
                    output_queue.put((self.addr, "end"))
                    if assign_match_result == 0:
                        self.ended_all = True


def print_log(outstr, file=None):
    curtime = time.time()
    strdate = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(curtime))
    outstring = "[" + strdate + "]" + " " + outstr
    if not file:
        print(outstring)
        file = log_file
    fout = open(file, "a")
    fout.write(outstring)
    fout.write("\n")
    fout.close()


def connect_addr(addr, trecv, conn):
    outstr = "Client " + addr + " connected."
    print_log(outstr)
    trecvs[addr] = (trecv, conn)


def disconnect_addr(addr):
    outstr = "Client " + addr + " disconnected."
    print_log(outstr)
    if addr in trecvs.keys():
        del trecvs[addr]


def recv_client(conn, addr):
    global recv_str, recv_mutex
    while True:
        try:
            data = conn.recv(5242800).decode()
            if not data:
                disconnect_addr(addr)
                return
            if recv_mutex.acquire():
                if addr not in recv_str.keys():
                    recv_str[addr] = ""
                recv_str[addr] = recv_str[addr] + data
                sdata = recv_str[addr].split("\n")
                recv_str[addr] = sdata[-1]
                sdata = sdata[:-1]
                for edata in sdata:
                    input_queue.put((addr, edata))
                    out_str = repr(("input", addr, edata))
                    print_log(out_str, net_log_file)
                recv_mutex.release()
        except:
            disconnect_addr(addr)
            if addr in clients_state.keys():
                if clients_state[addr].match:
                    if clients_state[addr].match.result == None:
                        outstr = (
                            "Game "
                            + repr(clients_state[addr].match.group_id)
                            + " failed on Client "
                            + addr
                            + "."
                        )
                        print_log(outstr)
                        clients_state[addr].match.reinit()
                del clients_state[addr]
            return


def output_client():
    while True:
        while True:
            try:
                addr, outstr = output_queue.get(timeout=1.0)
                break
            except Empty:
                continue
        out_str = repr(("output", addr, outstr))
        if not outstr.startswith("engine send "):
            print_log(out_str, net_log_file)
        else:
            print_log(repr(("output", addr, "engine send ********")), net_log_file)
        if addr in trecvs.keys():
            conn = trecvs[addr][1]
            conn.sendall((outstr + "\n").encode())
            if outstr == "end":
                disconnect_addr(addr)


def accept_client(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind((host, port))
    s.listen(1)
    while True:
        conn, addr = s.accept()
        addr = addr[0] + ":" + str(addr[1])
        trecv = threading.Thread(target=recv_client, args=(conn, addr), daemon=True)
        connect_addr(addr, trecv, conn)
        trecv.start()
        clients_state[addr] = Client_state(curpath, addr)
        input_queue.put((addr, "connected"))
        out_str = repr(("input", addr, "connected"))
        print_log(out_str, net_log_file)
    conn.close()


def check_end():
    while True:
        end_flag = True
        for client_addr, client in clients_state.items():
            if not client.ended_all:
                end_flag = False
        if not output_queue.empty():
            end_flag = False
        if not ftp_queue.empty():
            end_flag = False
        if tournament_state.leftmatches > 0:
            end_flag = False
        if end_flag:
            print_log("Server ended.")
            os._exit(0)
        time.sleep(1)


def parse_line_tournament(line):
    try:
        left, right = line.split("=")
        left = left.strip()
        right = right.strip()
        right = re.sub(r"\s+", " ", right)
        if " " in right:
            return (left, right.split(" "))
        else:
            return (left, right)
    except:
        return None


def read_tournament(tournament_file):
    fin = open(tournament_file, "r")
    tournament_map = {}
    while True:
        reads = fin.readline()
        if reads == None or len(reads) == 0:
            break
        line = parse_line_tournament(reads)
        if line:
            tournament_map[line[0]] = line[1]
    fin.close()
    return tournament_map


def parse_line_opening(line):
    try:
        line = line.strip()
        line = re.sub(r"\s+", "", line)
        return line
    except:
        return None


def opening2pos(opening, board_size):
    opening = opening.split(",")
    hboard = board_size // 2
    pos = ""
    for i in range(len(opening) // 2):
        curx = hboard + int(opening[2 * i])
        cury = hboard + int(opening[2 * i + 1])
        pos = pos + chr(ord("a") + curx)
        pos = pos + str(1 + cury)
    return pos


def opening_pos2psq(pos):
    poses = re.findall(r"[a-z][0-9]{1,2}", pos)
    cur_psq = ""
    for p in poses:
        px = ord(p[0]) - ord("a") + 1
        py = int(p[1:])
        cur_psq += str(px) + "," + str(py) + "," + "0\n"
    return cur_psq


def opening_reverse(pos):
    count = 0
    for c in pos:
        if c >= "a" and c <= "z":
            count += 1
    if count % 2 == 1:
        return True
    else:
        return False


def opening_length(pos):
    count = 0
    for c in pos:
        if c >= "a" and c <= "z":
            count += 1
    return count


def read_opening(opening_file, board_size):
    fin = open(opening_file, "r")
    openings_list = []
    while True:
        reads = fin.readline()
        if reads == None or len(reads) == 0:
            break
        line = parse_line_opening(reads)
        if line:
            openings_list.append(opening2pos(line, board_size))
    fin.close()
    if len(openings_list) == 0:
        openings_list.append("")
    return openings_list


class Ftp_Queue:
    def __init__(self):
        self.mutex = threading.Lock()
        self.ele = []

    def get(self):
        while True:
            if self.mutex.acquire():
                if not self.ele:
                    self.mutex.release()
                else:
                    ret = self.ele[0]
                    del self.ele[0]
                    self.mutex.release()
                    return ret
            time.sleep(1)

    def put(self, ele):
        if self.mutex.acquire():
            if ele not in self.ele:
                self.ele.append(ele)
            self.mutex.release()

    def put_to_head(self, ele):
        if self.mutex.acquire():
            self.ele.insert(0, ele)
            self.mutex.release()

    def empty(self):
        if self.mutex.acquire():
            if not self.ele:
                self.mutex.release()
                return True
            else:
                self.mutex.release()
                return False


def ssh_connect():
    if remote_info:
        import paramiko

        ssh_server = remote_info[0]
        if ":" in ssh_server:
            ssh_server, port = remote_info[0].rsplit(":", 1)
            port = int(port)
        else:
            port = 22
        username = remote_info[1]
        password = remote_info[2]
        tra = paramiko.Transport((ssh_server, port))
        tra.connect(username=username, password=password)
        sftp = paramiko.SFTPClient.from_transport(tra)
        return (tra, sftp)


def ssh_upload(upfile, is_online):
    if remote_info:
        ftp_queue.put((upfile, is_online))


def ssh_upload_process():
    global ftp_queue
    if remote_info:
        while True:
            upfile, is_online = ftp_queue.get()
            try:
                if is_online:
                    r_path = remote_info[3]
                else:
                    r_path = remote_info[4]
                if not r_path[-1] == "/":
                    r_path = r_path + "/"
                sftp.put(upfile, r_path + upfile.split(slash)[-1])
            except:
                ftp_queue.put_to_head((upfile, is_online))


def ssh_quit():
    tra.close()


if __name__ == "__main__":
    import argparse

    _argp = argparse.ArgumentParser(description="GomocupJudge tournament server")
    _argp.add_argument("tournament", help="Tournament config name (without .txt)")
    _argp.add_argument("port", type=int, help="TCP port to listen on")
    _argp.add_argument(
        "--web-host",
        default="127.0.0.1",
        help="Built-in web dashboard bind host (default: 127.0.0.1)",
    )
    _argp.add_argument(
        "--web-port",
        type=int,
        default=8080,
        help="Built-in web dashboard port (default: 8080)",
    )
    _argp.add_argument(
        "--no-web",
        action="store_true",
        help="Disable built-in web dashboard",
    )
    _cli_args = _argp.parse_args()

    trecvs = {}
    clients_state = {}
    input_queue = Queue(maxsize=0)
    output_queue = Queue(maxsize=0)

    curpath = sys.path[0]
    curos = platform.system()
    if curos == "Windows":
        slash = "\\"
    else:
        slash = "/"

    recv_str = {}
    recv_mutex = threading.Lock()
    tournament_name = _cli_args.tournament
    tournament_file = curpath + slash + "tournament" + slash + tournament_name + ".txt"
    tournament = read_tournament(tournament_file)
    tur_name = tournament["name"]
    board_size = tournament["board"]
    rule = tournament["rule"]
    opening_file = curpath + slash + "opening" + slash + tournament["opening"] + ".txt"
    engines = tournament["engines"]
    if "engine_ratings" in tournament.keys():
        engine_ratings = list(map(int, tournament["engine_ratings"]))
    else:
        engine_ratings = [0 for i in range(len(engines))]
    rating_diff = int(tournament.get("rating_diff", "0"))
    is_tournament = int(tournament["tournament"]) > 0
    time_turn = tournament["time_turn"]
    time_match = tournament["time_match"]
    tolerance = tournament["tolerance"]
    memory = tournament["memory"]
    real_time_pos = int(tournament["real_time_pos"])
    if real_time_pos > 0:
        real_time_pos = True
    else:
        real_time_pos = False
    real_time_message = int(tournament["real_time_message"])
    if real_time_message > 0:
        real_time_message = True
    else:
        real_time_message = False
    try:
        upload_ratio = string.atof(tournament["upload_ratio"])
    except:
        upload_ratio = 1.0
    try:
        upload_offline_result = int(tournament["upload_offline_result"])
        if upload_offline_result == 1:
            upload_offline_result = True
        else:
            upload_offline_result = False
    except:
        upload_offline_result = True
    remote_name = tournament["remote"]
    if remote_name:
        remote_file = curpath + slash + "remote" + slash + remote_name + ".txt"
        remote = read_tournament(remote_file)
        remote_host = remote["host"]
        remote_username = remote["username"]
        remote_password = remote["password"]
        remote_path = remote["remotepath"]
        if not remote_path[-1] == "/":
            remote_path = remote_path + "/"
        remote_online_path = remote_path + "/"
        remote_tur_path = remote_path + tur_name + "/"
        remote_info = (
            remote_host,
            remote_username,
            remote_password,
            remote_online_path,
            remote_tur_path,
        )
    else:
        remote_info = None
    ftp_queue = Ftp_Queue()
    tra = ssh_connect()
    if tra:
        tra, sftp = tra
    result_dir = curpath + slash + "result" + slash + tur_name
    if os.path.exists(result_dir):
        if not os.path.isdir(result_dir):
            os.remove(result_dir)
            os.makedirs(result_dir)
    else:
        os.makedirs(result_dir)
    log_file = result_dir + slash + "log.txt"
    net_log_file = result_dir + slash + "netlog.txt"
    state_file = result_dir + slash + "state.txt"
    result_file = result_dir + slash + "result.txt"
    message_file = result_dir + slash + "message.txt"
    openings = read_opening(opening_file, int(board_size))

    tournament_state = Tournament(
        curpath,
        engines,
        engine_ratings,
        rating_diff,
        tur_name,
        board_size,
        rule,
        openings,
        is_tournament,
        time_turn,
        time_match,
        tolerance,
        memory,
        real_time_pos,
        real_time_message,
    )

    host = "0.0.0.0"
    port = int(_cli_args.port)
    taccept = threading.Thread(target=accept_client, args=(host, port), daemon=True)
    taccept.start()
    toutput = threading.Thread(target=output_client, daemon=True)
    toutput.start()
    tend = threading.Thread(target=check_end, daemon=True)
    tend.start()
    tftp = threading.Thread(target=ssh_upload_process, daemon=True)
    tftp.start()

    # Optional built-in live web viewer (enabled by default on 127.0.0.1:8080)
    web_dashboard = None
    if not _cli_args.no_web:
        try:
            _src_dir = os.path.abspath(os.path.join(curpath, "..", "src"))
            if os.path.isdir(_src_dir) and _src_dir not in sys.path:
                sys.path.insert(0, _src_dir)
            from gomocup.web.app import RULE_LABELS, parse_psq_moves, start_web_dashboard

            def _build_web_snapshot():
                ts = tournament_state
                done = sum(1 for m in ts.matches if m.result is not None)
                total = len(ts.matches)
                live = []
                cli_list = []
                for addr, cs in list(clients_state.items()):
                    cli_list.append(
                        {
                            "addr": addr,
                            "active": bool(cs.active),
                            "started": bool(cs.started),
                        }
                    )
                    if cs.active and cs.match is not None:
                        parsed = parse_psq_moves(
                            cs.cur_pos or "", default_board_size=int(ts.board_size)
                        )
                        if not (cs.match.reverse ^ cs.match.swapped):
                            p1, p2 = cs.match.player1[1], cs.match.player2[1]
                        else:
                            p1, p2 = cs.match.player2[1], cs.match.player1[1]
                        live.append(
                            {
                                "id": f"{cs.match.round}_{cs.match.player1[0]}_{cs.match.player2[0]}",
                                "client": addr,
                                "player1": p1,
                                "player2": p2,
                                "board_size": int(cs.match.board_size),
                                "moves": parsed["moves"],
                                "move_count": len(parsed["moves"]),
                            }
                        )
                ratings_out = [
                    {"idx": int(r[0]), "elo": r[1], "name": r[2]}
                    for r in ts.ratings
                ]
                return {
                    "tournament": {
                        "name": ts.tur_name,
                        "board_size": int(ts.board_size),
                        "rule": int(ts.rule),
                        "rule_label": RULE_LABELS.get(int(ts.rule), str(ts.rule)),
                        "done_matches": done,
                        "total_matches": total,
                    },
                    "engines": list(ts.engines),
                    "ratings": ratings_out,
                    "lresult": [list(x) for x in ts.lresult],
                    "mresult": [[list(c) for c in row] for row in ts.mresult],
                    "live_games": live,
                    "clients": cli_list,
                }

            web_dashboard = start_web_dashboard(
                host=_cli_args.web_host,
                port=_cli_args.web_port,
                server_dir=curpath,
                state_provider=_build_web_snapshot,
            )
            print_log(f"Web dashboard running at {web_dashboard.url}")
        except Exception as _we:
            print_log(f"Web dashboard unavailable: {_we}")

    print_log("Server started.")

    while True:
        while True:
            try:
                cur_input = input_queue.get(timeout=1.0)
                break
            except Empty:
                continue
        print(cur_input)
        inaddr = cur_input[0]
        instr = cur_input[1].strip()
        sinstr = re.split(r"\s", instr)
        cur_client = clients_state[inaddr]
        if len(sinstr) == 0:
            continue
        if sinstr[0].lower() == "connected":
            cur_client.active = False
            cur_client.blacklist = None
            cur_client.process(output_queue)
        elif sinstr[0].lower() == "yes":
            if cur_client.ask == "player1":
                cur_client.has_player1 = True
                cur_client.process(output_queue)
            elif cur_client.ask == "player2":
                cur_client.has_player2 = True
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "no":
            if cur_client.ask == "player1":
                cur_client.has_player1 = False
                cur_client.process(output_queue)
            elif cur_client.ask == "player2":
                cur_client.has_player2 = False
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "ok":
            if cur_client.ask == "match":
                cur_client.started = True
                cur_client.save_pos("")
            elif cur_client.ask == "real_time_pos":
                cur_client.sent_real_time_pos = True
                cur_client.process(output_queue)
            elif cur_client.ask == "real_time_message":
                cur_client.sent_real_time_message = True
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "received":
            if cur_client.ask == "player1":
                cur_client.has_player1 = None
                cur_client.process(output_queue)
            elif cur_client.ask == "player2":
                cur_client.has_player2 = None
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "match":
            if sinstr[1].lower() == "finished":
                pos = sinstr[2]
                message = sinstr[3]
                result = sinstr[4]
                end_with = sinstr[5]
                cur_client.end(pos, message, result, end_with)
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "pos":
            if real_time_pos:
                tmp_pos = sinstr[1]
                cur_client.tmp_pos = tmp_pos
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "message":
            if real_time_message:
                tmp_message = sinstr[1]
                cur_client.tmp_message = tmp_message
                cur_client.process(output_queue)
        elif sinstr[0].lower() == "blacklist":
            if cur_client.ask == "blacklist":
                if sinstr[1] == "None":
                    cur_client.blacklist = []
                else:
                    cur_client.blacklist = sinstr[1].split(";")
                tournament_state.assign_match(cur_client)
                cur_client.process(output_queue)

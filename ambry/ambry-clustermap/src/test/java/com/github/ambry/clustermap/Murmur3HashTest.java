/*
 * Copyright 2024 LinkedIn Corp. All rights reserved.
 *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance with
 * the License. You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on
 * an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 */
package com.github.ambry.clustermap;

import java.nio.charset.StandardCharsets;
import org.junit.Test;

import static org.junit.Assert.*;


/**
 * Known-answer tests for {@link Murmur3Hash}, the hash BLAST uses to place blobs.
 *
 * <p>Placement depends on these digests byte for byte, so they are pinned against an independent implementation of the
 * same algorithm rather than against this class's own output.</p>
 */
public class Murmur3HashTest {
  /** {input, seed, h1, h2}, with the two digest halves as unsigned decimal. */
  private static final String[][] REFERENCE_VECTORS = {
      {"", "0", "0", "0"},
      {"a", "0", "9607679276477937801", "16624257681780017498"},
      {"ab", "0", "10631611042442844974", "16599888901876929709"},
      {"abc", "0", "13012657714217449575", "4297124817637354834"},
      {"abcd", "0", "13293420856045129039", "17438006512633243765"},
      {"abcdefgh", "0", "14738604482492337154", "5226723552457736353"},
      {"abcdefghijklmnop", "0", "14180213048082216739", "4842449962798279450"},
      {"abcdefghijklmnopq", "0", "8459014091212432983", "17067034679234858468"},
      {"hello world", "0", "5998619086395760910", "12364428806279881649"},
      {"10000000001.00000002", "0", "8551951564227120060", "7822830010488451723"},
      {"0:10000000001.00000002", "0", "18390773670101844560", "5864879592435741267"},
      {"8191:rbd_data.10000000001.00000ff2", "0", "17413481642378508330", "10719230915602945096"},
      {"", "1", "5048724184180415669", "5864299874987029891"},
      {"a", "1", "5182201742351716208", "7773302613527574312"},
      {"ab", "1", "10624248275872879756", "16585163368736999273"},
      {"abc", "1", "11279474511558894064", "14560921048646886764"},
      {"abcd", "1", "6030581221757532747", "10502543835320202615"},
      {"abcdefgh", "1", "1639468528556552526", "7340711452476114733"},
      {"abcdefghijklmnop", "1", "6778098450238825711", "146318849431323533"},
      {"abcdefghijklmnopq", "1", "7369688084608427973", "15583349750576367008"},
      {"hello world", "1", "15100083954761215456", "12120614469301239125"},
      {"10000000001.00000002", "1", "16736612015825122847", "8457763298921038613"},
      {"0:10000000001.00000002", "1", "6978713628333299589", "1543259717102221635"},
      {"8191:rbd_data.10000000001.00000ff2", "1", "7195756089931415998", "10302396455982244123"},
      {"", "625341585", "8697418762198582114", "3280460227958990424"},
      {"a", "625341585", "16052954400332101403", "1890500090742994047"},
      {"ab", "625341585", "14449912079593860200", "2610412704424654139"},
      {"abc", "625341585", "8915844293859625637", "7423146069041237096"},
      {"abcd", "625341585", "12360457348249991291", "13586801311838103607"},
      {"abcdefgh", "625341585", "12089494545789399272", "17315281770500037330"},
      {"abcdefghijklmnop", "625341585", "17870272336318135563", "13160397483251201057"},
      {"abcdefghijklmnopq", "625341585", "1163397369744933354", "9387077824731731235"},
      {"hello world", "625341585", "13869730257996845509", "11932294022166960570"},
      {"10000000001.00000002", "625341585", "16512760930795390971", "7752231255383500421"},
      {"0:10000000001.00000002", "625341585", "14228846459071463362", "6271478738952894287"},
      {"8191:rbd_data.10000000001.00000ff2", "625341585", "15073322686999455410", "17441944845963224718"},
  };

  @Test
  public void matchesReferenceVectors() {
    for (String[] vector : REFERENCE_VECTORS) {
      byte[] input = vector[0].getBytes(StandardCharsets.UTF_8);
      int seed = Integer.parseInt(vector[1]);
      long[] digest = Murmur3Hash.hash128(input, seed);

      String label = "input \"" + vector[0] + "\" seed " + seed;
      assertEquals(label + " h1", Long.parseUnsignedLong(vector[2]), digest[0]);
      assertEquals(label + " h2", Long.parseUnsignedLong(vector[3]), digest[1]);
    }
  }

  @Test
  public void hashesTheEmptyInputToZeroUnderSeedZero() {
    long[] digest = Murmur3Hash.hash128(new byte[0], 0);
    assertEquals(0L, digest[0]);
    assertEquals(0L, digest[1]);
  }

  @Test
  public void lowHalfMatchesTheFullDigest() {
    byte[] input = "hello world".getBytes(StandardCharsets.UTF_8);
    assertEquals(Murmur3Hash.hash128(input, 7)[0], Murmur3Hash.hashBytes(input, 7));
    assertEquals(Murmur3Hash.hashBytes(input, 7), Murmur3Hash.hashString("hello world", 7));
  }

  @Test
  public void hashesLongsInLittleEndianOrder() {
    // Byte-identical to the Ceph prototype's ceph_pg_sample::detail::draw for the same seed and inputs, so that both
    // systems run the same function. These values were taken from an independent implementation.
    int seed = 0x424c5344;
    assertEquals(Long.parseUnsignedLong("11697757465275471240"), Murmur3Hash.hashLongPair(0L, 0L, seed));
    assertEquals(Long.parseUnsignedLong("1178799008166795109"), Murmur3Hash.hashLongPair(1L, 0L, seed));
    assertEquals(Long.parseUnsignedLong("11776941698969231834"), Murmur3Hash.hashLongPair(0L, 1L, seed));
    assertEquals(Long.parseUnsignedLong("7841137486615605325"), Murmur3Hash.hashLongPair(-1L, -1L, seed));
    assertEquals(Long.parseUnsignedLong("2576693567945429391"),
        Murmur3Hash.hashLongPair(1234605616436508552L, 7L, seed));
  }

  @Test
  public void treatsTheSeedAsUnsigned() {
    // The reference implementation widens the 32-bit seed without sign extension. Guava sign-extends instead, so the
    // two disagree for negative seeds; BLAST's seeds are positive, where they agree. Pinning this keeps the Java and
    // C++ prototypes identical across the whole seed range.
    byte[] input = "abc".getBytes(StandardCharsets.UTF_8);
    assertEquals(Long.parseUnsignedLong("6497983451653082904"), Murmur3Hash.hashBytes(input, -1));
    assertEquals(Long.parseUnsignedLong("2357023480823519452"), Murmur3Hash.hashBytes(input, 0x424c5354));
  }

  @Test
  public void separatesKeysThatDifferOnlyInLength() {
    assertNotEquals(Murmur3Hash.hashString("abc", 0), Murmur3Hash.hashString("abcd", 0));
    assertNotEquals(Murmur3Hash.hashString("abc", 0), Murmur3Hash.hashString("abc ", 0));
  }

  @Test
  public void separatesIdenticalKeysUnderDifferentSeeds() {
    assertNotEquals(Murmur3Hash.hashString("abc", 0), Murmur3Hash.hashString("abc", 1));
  }

  /** Reference digests of the first 41 prefixes of "abcdefg...", seed 3, as unsigned decimal. */
  private static final String[] TAIL_LENGTH_VECTORS = {
      "8779008611884021576",
      "10855531421377665213",
      "17605618660028979654",
      "17204973570737615718",
      "4809360471981159172",
      "5603182182004031454",
      "14485100274020581728",
      "3113283666908213379",
      "9036421446591355554",
      "14661129230073280462",
      "492138637949886779",
      "17470312277606966445",
      "17068387264466600637",
      "18266470893070834451",
      "13763760230871065103",
      "9141973233407464325",
      "14926572601124932389",
      "11312751446183499013",
      "7262679933893668738",
      "1138171320724837571",
      "12432334927969282428",
      "10816479754508690075",
      "10603655312021318098",
      "12278278177362439113",
      "4849544746402612366",
      "12123084217190437073",
      "13079872502807442889",
      "8068639502086522916",
      "3491052004433286061",
      "6444308715135280152",
      "3513828651421859360",
      "15466800655393633167",
      "10644163076812147266",
      "4378727320502318389",
      "18016151737790918000",
      "1624228678260529769",
      "18037716882852258688",
      "8287609615836565452",
      "15813240661833910606",
      "16387085779535308778",
      "10836248106409908299",
  };

  @Test
  public void hashesEveryTailLengthCorrectly() {
    // The tail switch has a distinct branch per length modulo 16, and a missing fallthrough in any one of them would
    // corrupt placement only for keys of that length. Walking past two full blocks exercises every branch.
    StringBuilder builder = new StringBuilder();
    for (int length = 0; length < TAIL_LENGTH_VECTORS.length; length++) {
      byte[] input = builder.toString().getBytes(StandardCharsets.UTF_8);
      assertEquals("length " + length, Long.parseUnsignedLong(TAIL_LENGTH_VECTORS[length]),
          Murmur3Hash.hashBytes(input, 3));
      builder.append((char) ('a' + (length % 26)));
    }
  }
}
